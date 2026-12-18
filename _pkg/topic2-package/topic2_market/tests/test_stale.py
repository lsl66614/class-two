"""
[INPUT]: 依赖 src/main._check_stale 与 src/db；临时 SQLite 库 + 临时输出目录，不联网
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_stale.py
[POS]: 陈旧检测（#3 修复）的回归测试。
       原实现读 result.json 的 generated_at，而 --offline 每次重放都会刷新它——
       连着跑几次离线重放，调度停摆三天照样报"数据新鲜"。
       本测试把那个失效场景固化成断言：库内 fetched_at 很旧、result.json 很新，
       必须判陈旧。这个用例跑不通，陈旧检测等于没有。
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import json
import logging
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT.parent / "common"))

import logger as logger_mod  # noqa: E402

logger_mod.setup = lambda name: logging.getLogger(name)   # 别污染真实日志

import config  # noqa: E402

_tmp = Path(tempfile.mkdtemp())
config.DSN = f"sqlite:///{(_tmp / 'stale.db').as_posix()}"
config.OUTPUT_DIR = _tmp / "output"
config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

import db  # noqa: E402
import main  # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def write_result(generated_at: str) -> None:
    (config.OUTPUT_DIR / "result.json").write_text(
        json.dumps({"generated_at": generated_at}, ensure_ascii=False), encoding="utf-8")


def seed_db(fetched_at: str) -> None:
    """建表并写一行，fetched_at 可控。"""
    db.init_schema()
    con = sqlite3.connect(_tmp / "stale.db")
    con.execute("""INSERT OR REPLACE INTO market_quote
        (category, trade_date, product, place, price_kg, fetched_at)
        VALUES ('苹果','2026-12-16','红富士','山东临沂市沂南县',6.0,?)""",
        (fetched_at,))
    con.commit()
    con.close()


now = datetime.now()
OLD = (now - timedelta(hours=70)).strftime("%Y-%m-%d %H:%M:%S")   # 库里最后一次真采：70h 前
FRESH = now.strftime("%Y-%m-%d %H:%M:%S")                          # result.json：刚刚

# ---------------------------------------------------------------
print("=" * 60)
print("[1] 核心用例：数据旧、图新（离线重放把 generated_at 洗成刚刚）")
print("=" * 60)
seed_db(OLD)
write_result(FRESH)
st = main._check_stale(offline=True)
check("必须判为陈旧", st["stale"] is True,
      f"实际 stale={st['stale']}——原实现在这里返回 False，正是 #3 的缺陷")
check("基准取的是库内 fetched_at，不是 generated_at",
      st["previous_generated_at"] == OLD, f"实际 {st['previous_generated_at']}")
check("年龄按真实采集时间算（约 70 小时）",
      69 < st["age_hours"] < 71, f"实际 {st['age_hours']}")
check("note 里说明本次是离线重放", "离线重放" in st["note"], st["note"])
check("basis 字段可追溯到数据来源", bool(st.get("basis")), str(st.get("basis")))

# ---------------------------------------------------------------
print("\n[2] 真实采集过之后应当恢复新鲜")
# ---------------------------------------------------------------
seed_db(FRESH)
st = main._check_stale()
check("库内有今天的采集 → 不陈旧", st["stale"] is False, f"age={st['age_hours']}")
check("不陈旧时不谎称离线重放", "离线重放" not in st["note"])

# ---------------------------------------------------------------
print("\n[3] 首次运行（库不存在、没有 result.json）")
# ---------------------------------------------------------------
# 不去删被占用的旧库文件，直接换一个新路径 + 重建 engine：
# SQLite 的写连接没释放就 unlink，Windows 上会抛 PermissionError
if db._engine is not None:
    db._engine.dispose()
config.DSN = f"sqlite:///{(_tmp / 'never-created.db').as_posix()}"
db._engine = None
(config.OUTPUT_DIR / "result.json").unlink(missing_ok=True)
st = main._check_stale()
check("无库无历史时不崩、判不陈旧", st["stale"] is False)
check("note 说明是首次运行", "首次运行" in st["note"], st["note"])

# ---------------------------------------------------------------
print("\n[4] 库为空表但 result.json 有旧值 → 退回备用来源")
# ---------------------------------------------------------------
db.init_schema()
write_result(OLD)
st = main._check_stale()
check("退回 result.json 作基准", st["previous_generated_at"] == OLD,
      f"实际 {st['previous_generated_at']}")
check("退回后仍能判陈旧", st["stale"] is True)
check("basis 标明用的是备用来源", "库表尚未建立" in (st.get("basis") or ""),
      str(st.get("basis")))

# ---------------------------------------------------------------
print("\n[5] result.json 时间戳坏了 → 不崩，跳过判断")
# ---------------------------------------------------------------
write_result("昨天下午")
st = main._check_stale()
check("坏时间戳不抛异常", st["stale"] is False)
check("坏时间戳时给出可诊断的 note", "无法解析" in st["note"], st["note"])

print("\n" + "=" * 60)
print(f"===== {PASS} 通过 / {FAIL} 失败 =====")
print("=" * 60)
sys.exit(0 if FAIL == 0 else 1)

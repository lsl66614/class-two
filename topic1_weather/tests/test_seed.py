"""
[INPUT]: 依赖同目录 seed_drift_demo 与 db；依赖临时 SQLite 库隔离，不碰 data/weather.db
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_seed.py
[POS]: 演示数据种子脚本的回归测试。核心是三条纪律：
       1. 注入的行必须标 source='demo'，绝不冒充 live；
       2. purge 只删 demo，一行 live 都不能碰；
       3. 固定种子 → 结果可复现，报告里的数字才与图对得上。
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import sys
import tempfile
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config          # noqa: E402
import db              # noqa: E402

_tmp = Path(tempfile.mkdtemp()) / "test.db"
config.DSN = f"sqlite:///{_tmp.as_posix()}"
db._engine = None
db.init_schema()

import seed_drift_demo as seed  # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def _live_row(fdate, slot="2026-12-17 18:41", high=6):
    return {"station_id": "57083", "city": "郑州", "forecast_date": fdate,
            "fetched_date": slot, "lead_days": 0, "high_temp": high, "low_temp": -1,
            "day_text": "多云", "night_text": "晴", "day_wind": "南风3级",
            "night_wind": "北风2级", "fetched_at": f"{slot}:00", "source": "live"}


def _reset():
    with db.get_engine().begin() as c:
        c.execute(text("DELETE FROM forecast_history"))


def _by_source():
    with db.get_engine().connect() as c:
        return dict(c.execute(text(
            "SELECT source, COUNT(*) FROM forecast_history GROUP BY source")).all())


def _slots(source=None):
    q = "SELECT DISTINCT fetched_date FROM forecast_history"
    p = {}
    if source:
        q += " WHERE source = :s"
        p["s"] = source
    with db.get_engine().connect() as c:
        return sorted(r[0] for r in c.execute(text(q), p))


# ============================================================
# 1. 没有真实采集行时不注入（不能凭空造基准）
# ============================================================
print("\n[1] 无基准时不注入")
_reset()
r = seed.seed(days=2)
check("无 live 行时不写入", r["written"] == 0, f"实际 {r['written']}")
check("给出原因", "没有真实采集行" in r["reason"], f"实际 {r['reason']!r}")
check("表仍为空", _by_source() == {}, f"实际 {_by_source()}")


# ============================================================
# 2. 正常回填：标 demo，不污染 live
# ============================================================
print("\n[2] 回填标 demo")
_reset()
db.insert_forecast_history([
    _live_row("2026-12-17"), _live_row("2026-12-18", high=8),
    _live_row("2026-12-19", high=5),
])
r = seed.seed(days=2)
check("回填 2 个时次", len(r["slots"]) == 2, f"实际 {r['slots']}")
check("写入 6 行（2 时次 × 3 目标日）", r["written"] == 6, f"实际 {r['written']}")
check("live 仍为 3 行", _by_source().get("live") == 3, f"实际 {_by_source()}")
check("demo 为 6 行", _by_source().get("demo") == 6, f"实际 {_by_source()}")

live_slots = _slots("live")
demo_slots = _slots("demo")
check("live 时次未被改动", live_slots == ["2026-12-17 18:41"], f"实际 {live_slots}")
check("demo 时次是回填的两天", demo_slots == ["2026-12-15 07:00", "2026-12-16 07:00"],
      f"实际 {demo_slots}")
check("demo 与 live 时次不重叠", not set(demo_slots) & set(live_slots))

# 回填行的 target date 与真实行一致（同一批目标日）
with db.get_engine().connect() as c:
    fdates = [r[0] for r in c.execute(text(
        "SELECT DISTINCT forecast_date FROM forecast_history "
        "WHERE source='demo' ORDER BY forecast_date"))]
check("演示数据覆盖同一批目标日",
      fdates == ["2026-12-17", "2026-12-18", "2026-12-19"], f"实际 {fdates}")

# lead_days 必须按新的采集日重算，不能沿用基准时次的值
with db.get_engine().connect() as c:
    lead = c.execute(text(
        "SELECT lead_days FROM forecast_history "
        "WHERE source='demo' AND fetched_date='2026-12-16 07:00' "
        "AND forecast_date='2026-12-18'")).scalar()
check("lead_days 按演示时次重算（12-16 报 12-18 = 2 天）", lead == 2, f"实际 {lead}")


# ============================================================
# 3. purge 只删 demo
# ============================================================
print("\n[3] purge 只删 demo")
n = seed.purge()
check("清除 6 行 demo", n == 6, f"实际 {n}")
check("live 一行不少", _by_source().get("live") == 3, f"实际 {_by_source()}")
check("demo 已清零", "demo" not in _by_source(), f"实际 {_by_source()}")

n = seed.purge()
check("重复 purge 删 0 行", n == 0, f"实际 {n}")


# ============================================================
# 4. 固定种子可复现
# ============================================================
print("\n[4] 可复现")
_reset()
db.insert_forecast_history([_live_row("2026-12-18", high=6),
                            _live_row("2026-12-19", high=5)])
seed.seed(days=2, seed_value=42)
with db.get_engine().connect() as c:
    first = [tuple(r) for r in c.execute(text(
        "SELECT fetched_date, forecast_date, high_temp, low_temp, day_text "
        "FROM forecast_history WHERE source='demo' ORDER BY 1,2"))]

seed.purge()
seed.seed(days=2, seed_value=42)
with db.get_engine().connect() as c:
    second = [tuple(r) for r in c.execute(text(
        "SELECT fetched_date, forecast_date, high_temp, low_temp, day_text "
        "FROM forecast_history WHERE source='demo' ORDER BY 1,2"))]

check("同种子两次注入结果完全一致", first == second,
      f"第一次 {len(first)} 行 vs 第二次 {len(second)} 行")

seed.purge()
seed.seed(days=2, seed_value=99)
with db.get_engine().connect() as c:
    third = [tuple(r) for r in c.execute(text(
        "SELECT fetched_date, forecast_date, high_temp, low_temp, day_text "
        "FROM forecast_history WHERE source='demo' ORDER BY 1,2"))]
check("不同种子产生不同数据（说明种子真的生效）", first != third)


# ============================================================
# 5. 重复注入幂等：同一时次不会翻倍
# ============================================================
print("\n[5] 重复注入幂等")
seed.purge()
_reset()
db.insert_forecast_history([_live_row("2026-12-18")])
seed.seed(days=1, seed_value=7)
n1 = _by_source().get("demo")
seed.seed(days=1, seed_value=7)
n2 = _by_source().get("demo")
check("同一时次重复注入不增行", n1 == n2, f"第一次 {n1} 行，第二次 {n2} 行")


print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

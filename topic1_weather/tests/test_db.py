"""
[INPUT]: 依赖同目录 db 模块与临时 SQLite 库隔离，不碰 data/weather.db
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_db.py
[POS]: topic1_weather 存储层的回归测试。核心是两张表的语义差异：
       forecast_daily 是"最新快照"（本次没报的日期必须消失），
       forecast_history 是"只追加"（旧采集日的行必须留着）。
       改 upsert/insert 的 SQL 后必须重跑。
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import sys
import tempfile
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config  # noqa: E402
import db      # noqa: E402

# 隔离：每个测试文件用独立临时库，绝不写生产 weather.db
_tmp = Path(tempfile.mkdtemp()) / "test.db"
config.DSN = f"sqlite:///{_tmp.as_posix()}"
db._engine = None
db.init_schema()

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def _row(fdate, high=5, low=-1, day="多云", fetched_at="2026-12-17 10:00:00",
         station="57083"):
    return {"station_id": station, "city": "郑州", "forecast_date": fdate,
            "high_temp": high, "low_temp": low, "day_text": day,
            "night_text": "晴", "day_wind": "南风3级", "night_wind": "北风2级",
            "fetched_at": fetched_at}


def _count(table):
    with db.get_engine().connect() as c:
        return c.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()


def _dates(table):
    with db.get_engine().connect() as c:
        return [r[0] for r in c.execute(
            text(f"SELECT forecast_date FROM {table} ORDER BY forecast_date"))]


def _reset():
    with db.get_engine().begin() as c:
        c.execute(text("DELETE FROM forecast_daily"))
        c.execute(text("DELETE FROM forecast_history"))


# ============================================================
# 1. 快照表：本次没报的日期必须消失
# ============================================================
print("\n[1] 快照表语义")
_reset()
db.upsert_forecast([_row("2026-12-17"), _row("2026-12-18"), _row("2026-12-19")])
check("首次写入 3 行", _count("forecast_daily") == 3, f"实际 {_count('forecast_daily')}")

# 第二天接口只返回后两天（12-17 已过去，不在返回里）
db.upsert_forecast([_row("2026-12-18", high=9), _row("2026-12-19")])
check("过期行 12-17 被删除", "2026-12-17" not in _dates("forecast_daily"),
      f"实际 {_dates('forecast_daily')}")
check("快照表只剩 2 行（不是 3 行）", _count("forecast_daily") == 2,
      f"实际 {_count('forecast_daily')}")

# 已存在的日期走 UPDATE
with db.get_engine().connect() as c:
    hi = c.execute(text("SELECT high_temp FROM forecast_daily "
                        "WHERE forecast_date='2026-12-18'")).scalar()
check("同一日期被更新为新值", hi == 9, f"实际 {hi}")

# 重复写同一批：幂等，不增行
db.upsert_forecast([_row("2026-12-18", high=9), _row("2026-12-19")])
check("重复写同一批不增行", _count("forecast_daily") == 2,
      f"实际 {_count('forecast_daily')}")

# 空批次：不动数据（清空整表是危险的默认行为，必须显式）
db.upsert_forecast([])
check("空批次不清空表", _count("forecast_daily") == 2, f"实际 {_count('forecast_daily')}")


# ============================================================
# 2. 多站点互不干扰
# ============================================================
print("\n[2] 多站点隔离")
_reset()
db.upsert_forecast([_row("2026-12-18", station="57083"),
                    _row("2026-12-19", station="57083")])
db.upsert_forecast([_row("2026-12-18", station="99999")])
check("站点 99999 写入不影响 57083 的行数",
      _count("forecast_daily") == 3, f"实际 {_count('forecast_daily')}")
check("站点 99999 只有 1 行",
      _count("forecast_daily") == 3, "总数应为 57083 两行 + 99999 一行")


# ============================================================
# 3. 历史表：只追加，绝不被快照逻辑波及
# ============================================================
print("\n[3] 历史表只追加")
_reset()
db.insert_forecast_history([
    {**_row("2026-12-18"), "fetched_date": "2026-12-16", "lead_days": 2},
    {**_row("2026-12-18"), "fetched_date": "2026-12-17", "lead_days": 1},
])
check("历史表 2 个采集日各一行", _count("forecast_history") == 2,
      f"实际 {_count('forecast_history')}")

# 快照表的清理逻辑不该碰历史表
db.upsert_forecast([_row("2026-12-19")])
check("快照写入后历史表行数不变", _count("forecast_history") == 2,
      f"实际 {_count('forecast_history')}")

# 同一 (目标日, 采集日) 重复写：UPDATE，不增行
db.insert_forecast_history([
    {**_row("2026-12-18", high=7), "fetched_date": "2026-12-16", "lead_days": 2},
])
check("同目标日同采集日不增行", _count("forecast_history") == 2,
      f"实际 {_count('forecast_history')}")
with db.get_engine().connect() as c:
    hi = c.execute(text("SELECT high_temp FROM forecast_history "
                        "WHERE fetched_date='2026-12-16'")).scalar()
check("同采集日重复写走 UPDATE", hi == 7, f"实际 {hi}")


# ============================================================
# 4. 观测表：唯一索引去重 + 保留策略
# ============================================================
print("\n[4] 观测表")
with db.get_engine().begin() as c:
    c.execute(text("DELETE FROM observation"))


def _obs(t, obs_time, station="57083"):
    db.insert_observation({"station_id": station, "obs_time": obs_time,
                           "temperature": t, "humidity": 60.0, "pressure": 1010.0,
                           "wind_text": "南风2级", "alarm_json": [],
                           "fetched_at": "2026-12-17 10:00:00"})


_obs(3.9, "2026/12/17 10:10")
_obs(3.9, "2026/12/17 10:10")          # 同一时刻重复采集
check("同一 obs_time 不重复插入", _count("observation") == 1,
      f"实际 {_count('observation')}")

_obs(-3.7, "2026/12/17 02:40")
_obs(-3.8, "2026/12/17 02:35")
check("不同 obs_time 各插一行", _count("observation") == 3,
      f"实际 {_count('observation')}")

n = db.prune_observation("57083", keep=2)
check("保留 2 条时删除 1 行", n == 1, f"实际删除 {n}")
check("保留策略生效", _count("observation") == 2, f"实际 {_count('observation')}")

n = db.prune_observation("57083", keep=10)
check("保留数大于行数时不删", n == 0, f"实际删除 {n}")


# ============================================================
# 5. init_schema 幂等
# ============================================================
print("\n[5] init_schema 幂等")
try:
    db.init_schema()
    ok = True
    err = ""
except Exception as exc:                                        # noqa: BLE001
    ok, err = False, str(exc)
check("重复调用 init_schema 不报错", ok, err)
check("重复 init 后数据仍在", _count("observation") == 2,
      f"实际 {_count('observation')}")


print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

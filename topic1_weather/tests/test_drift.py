"""
[INPUT]: 依赖同目录 drift 模块与 db；依赖临时 SQLite 库隔离，不碰 data/weather.db
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_drift.py
[POS]: topic1_weather 漂移分析层的回归测试。核心用例是"12-16 报小雪、12-17 改成中雪"，
       以及数据不足时必须优雅降级而不是报错。
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import sys
import tempfile
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config  # noqa: E402
import db      # noqa: E402

# 隔离：每个测试文件用独立临时库，绝不写生产 weather.db
_tmp = Path(tempfile.mkdtemp()) / "test.db"
config.DSN = f"sqlite:///{_tmp.as_posix()}"
db._engine = None
db.init_schema()

import drift  # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


_BASE = dict(station_id="57083", city="郑州", night_text="晴",
             day_wind="南风3级", night_wind="北风2级", fetched_at="2026-12-16 07:00:00")


def _row(fetched_date, forecast_date, day_text, high, low, lead=2):
    return {**_BASE, "fetched_date": fetched_date, "forecast_date": forecast_date,
            "lead_days": lead, "day_text": day_text,
            "high_temp": high, "low_temp": low}


def _reset():
    with db.get_engine().begin() as c:
        from sqlalchemy import text
        c.execute(text("DELETE FROM forecast_history"))


# ============================================================
# 1. 空表：必须优雅降级，不抛异常
# ============================================================
print("\n[1] 空表降级")
_reset()
h = drift.load_history()
check("空表返回带列名的 DataFrame", len(h) == 0 and "forecast_date" in h.columns,
      f"columns={list(h.columns)}")
d = drift.build_drift(h)
check("空表 ready=False", d["ready"] is False)
check("空表给出原因", bool(d["reason"]), f"reason={d['reason']!r}")
check("空表不出图", drift.render_drift_chart(d, h) is None)


# ============================================================
# 2. 只有一个采集日：数据不足，跳过而不是报错
# ============================================================
print("\n[2] 单采集日降级")
_reset()
db.insert_forecast_history([
    _row("2026-12-16", "2026-12-17", "多云", 5, -1, lead=1),
    _row("2026-12-16", "2026-12-18", "小雪", 2, -2, lead=2),
])
d = drift.build_drift(drift.load_history())
check("单采集日 ready=False", d["ready"] is False)
check("原因提到采集日数量", "采集日" in d["reason"], f"reason={d['reason']!r}")
check("单采集日仍记录采集日列表", d["fetch_days"] == ["2026-12-16"], f"实际 {d['fetch_days']}")


# ============================================================
# 3. 核心用例：12-16 报小雪，12-17 改成中雪
# ============================================================
print("\n[3] 核心用例：小雪 → 中雪")
_reset()
db.insert_forecast_history([
    _row("2026-12-16", "2026-12-18", "小雪", 2, -2, lead=2),
    _row("2026-12-17", "2026-12-18", "中雪", 1, -3, lead=1),
    # 另一个目标日两天报的一致，不该算改口
    _row("2026-12-16", "2026-12-19", "多云", 6, -1, lead=3),
    _row("2026-12-17", "2026-12-19", "多云", 6, -1, lead=2),
])
d = drift.build_drift(drift.load_history())
check("ready=True", d["ready"] is True)
check("采集日识别为 2 个", len(d["fetch_days"]) == 2, f"实际 {d['fetch_days']}")
check("只有 12-18 被判定改口", [t["forecast_date"] for t in d["changed_targets"]] == ["2026-12-18"],
      f"实际 {[t['forecast_date'] for t in d['changed_targets']]}")

w = d["weather_changes"]
check("天气现象改口被捕获", len(w) == 1 and w[0]["text_from"] == "小雪" and w[0]["text_to"] == "中雪",
      f"实际 {[(x['text_from'], x['text_to']) for x in w]}")

t18 = [t for t in d["targets"] if t["forecast_date"] == "2026-12-18"][0]
check("12-18 有两个版本", t18["n_versions"] == 2, f"实际 {t18['n_versions']}")
check("最高温累计漂移 -1℃", t18["total_high_shift"] == -1.0, f"实际 {t18['total_high_shift']}")
check("最低温累计漂移 -1℃", t18["total_low_shift"] == -1.0, f"实际 {t18['total_low_shift']}")
check("结论里写明小雪→中雪", "小雪→中雪" in d["summary"]["headline"],
      f"实际 {d['summary']['headline']}")


# ============================================================
# 4. 零温差不算改口（曾经的 bug：6℃→6℃ 被当成改口）
# ============================================================
print("\n[4] 零温差不算改口")
_reset()
db.insert_forecast_history([
    _row("2026-12-16", "2026-12-20", "晴", 6, 0, lead=4),
    _row("2026-12-17", "2026-12-20", "晴", 6, 0, lead=3),
])
d = drift.build_drift(drift.load_history())
check("完全一致时无改口", d["changed_targets"] == [],
      f"实际 {[t['forecast_date'] for t in d['changed_targets']]}")
check("结论说未发生改口", "未发生改口" in d["summary"]["headline"],
      f"实际 {d['summary']['headline']}")


# ============================================================
# 5. 缺失温度不造假：None 不能被当成 0 造出差值
# ============================================================
print("\n[5] 缺失温度不造假")
_reset()
db.insert_forecast_history([
    _row("2026-12-16", "2026-12-21", "多云", 5, None, lead=5),
    _row("2026-12-17", "2026-12-21", "多云", 5, -3, lead=4),
])
d = drift.build_drift(drift.load_history())
t21 = [t for t in d["targets"] if t["forecast_date"] == "2026-12-21"][0]
check("最低温漂移为 None 而不是 -3（不把缺失当 0）",
      t21["total_low_shift"] is None, f"实际 {t21['total_low_shift']}")
check("最高温没变则最高温漂移为 0", t21["total_high_shift"] == 0.0,
      f"实际 {t21['total_high_shift']}")
check("无温度漂移记录（只有最低温缺失、最高温未变）",
      d["temp_shifts"] == [], f"实际 {d['temp_shifts']}")


# ============================================================
# 6. analyze() 端到端
# ============================================================
print("\n[6] analyze() 端到端")
_reset()
db.insert_forecast_history([
    _row("2026-12-16", "2026-12-18", "小雪", 2, -2, lead=2),
    _row("2026-12-17", "2026-12-18", "中雪", 1, -3, lead=1),
])
r = drift.analyze()
check("analyze ready=True", r["ready"] is True)
check("analyze 产出图路径", r["chart"] and r["chart"].endswith("forecast_drift.html"),
      f"实际 {r['chart']}")
check("analyze 统计到 1 个改口目标日", r["n_changed"] == 1, f"实际 {r['n_changed']}")

# 清掉测试生成的图，不留在 output/ 里污染交付物
if r["chart"]:
    Path(r["chart"]).unlink(missing_ok=True)

# ============================================================
# 7. 同一天两次采集：必须各留一行，不能被覆盖
#    这是本次修复的核心。旧实现 fetched_date 只到日，07:00 与 19:00
#    共用主键，后一次 UPDATE 掉前一次，漂移分析永远只有一个版本。
# ============================================================
print("\n[7] 同一天两次采集")
_reset()
db.insert_forecast_history([
    # 同一天 07:00 报 12-18 晴 6℃
    {**_row("2026-12-17 07:00", "2026-12-18", "晴", 6, -1, lead=1)},
    # 同一天 19:00 改口成小雪 2℃
    {**_row("2026-12-17 19:00", "2026-12-18", "小雪", 2, -3, lead=1)},
])
h = drift.load_history()
check("同一天两次采集各留一行", len(h) == 2, f"实际 {len(h)} 行")
check("两个时次都被识别", sorted(h["fetched_date"].unique().tolist())
      == ["2026-12-17 07:00", "2026-12-17 19:00"],
      f"实际 {sorted(h['fetched_date'].unique().tolist())}")
check("同一天只算 1 个采集日", h["fetch_day"].nunique() == 1,
      f"实际 {h['fetch_day'].unique().tolist()}")

d = drift.build_drift(h)
check("同一天两次采集不构成跨天漂移（ready=False）", d["ready"] is False,
      f"实际 ready={d['ready']}")
check("降级原因写明时次数量", "2 个采集时次" in d["reason"], f"实际 {d['reason']}")
check("降级原因说明日内抖动不算改口", "日内" in d["reason"], f"实际 {d['reason']}")


# ============================================================
# 8. 跨天 + 当天两次：既算跨天漂移，也保留时次区分
# ============================================================
print("\n[8] 跨天且当天两次采集")
_reset()
db.insert_forecast_history([
    _row("2026-12-16 07:00", "2026-12-18", "多云", 5, -1, lead=2),
    _row("2026-12-17 07:00", "2026-12-18", "小雪", 2, -3, lead=1),
    _row("2026-12-17 19:00", "2026-12-18", "中雪", 1, -4, lead=1),
])
d = drift.build_drift(drift.load_history())
check("ready=True（2 个采集日）", d["ready"] is True, f"实际 {d['ready']}")
check("采集日 2 个", len(d["fetch_days"]) == 2, f"实际 {d['fetch_days']}")
check("采集时次 3 个", len(d["fetch_slots"]) == 3, f"实际 {d['fetch_slots']}")
check("headline 同时报采集日与时次",
      "2 个采集日" in d["summary"]["headline"] and "3 个时次" in d["summary"]["headline"],
      f"实际 {d['summary']['headline']}")

t18 = [t for t in d["targets"] if t["forecast_date"] == "2026-12-18"][0]
check("12-18 有三个版本", t18["n_versions"] == 3, f"实际 {t18['n_versions']}")
check("累计最高温漂移 5→1 = -4℃", t18["total_high_shift"] == -4.0,
      f"实际 {t18['total_high_shift']}")
check("每次改口都记录（多云→小雪→中雪）",
      [(x["text_from"], x["text_to"]) for x in t18["deltas"]]
      == [("多云", "小雪"), ("小雪", "中雪")],
      f"实际 {[(x['text_from'], x['text_to']) for x in t18['deltas']]}")

# 出图必须按 3 个时次画 3 条线
r = drift.analyze()
check("跨天有数据时出图", r["chart"] and r["chart"].endswith("forecast_drift.html"),
      f"实际 {r['chart']}")
if r["chart"]:
    html = Path(r["chart"]).read_text(encoding="utf-8")
    for slot in ("2026-12-16 07:00", "2026-12-17 07:00", "2026-12-17 19:00"):
        check(f"图上含时次 {slot} 的折线", slot in html, "HTML 里找不到该时次标签")
    Path(r["chart"]).unlink(missing_ok=True)


print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

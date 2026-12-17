"""
[INPUT]: 依赖同目录 main.run_offline 与 db；依赖临时 SQLite 库与临时 OUTPUT_DIR 隔离
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_offline.py
[POS]: 课题一离线重跑路径的回归测试。核心是三条纪律：
       1. 离线不写 forecast_daily / forecast_history（本次没有新数据）；
       2. 不伪造采集统计，clean_report 继承真实采集并标注 offline_replay；
       3. 图与建议必须与联网路径逐字一致（同一份 _finish）。
       全用桩替换网络，不联网。
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import json
import sys
import tempfile
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config          # noqa: E402
import db              # noqa: E402

# 隔离：临时库 + 临时输出目录，绝不碰生产 data/ 与 output/
_tmp = Path(tempfile.mkdtemp())
config.DSN = f"sqlite:///{(_tmp / 'test.db').as_posix()}"
config.OUTPUT_DIR = _tmp / "output"
config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
db._engine = None
db.init_schema()

import main   # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def _row(fdate, high=6, low=-1, day="多云", slot="2026-12-17 18:41"):
    return {"station_id": "57083", "city": "郑州", "forecast_date": fdate,
            "high_temp": high, "low_temp": low, "day_text": day,
            "night_text": "晴", "day_wind": "南风3级", "night_wind": "北风2级",
            "fetched_at": f"{slot}:00"}


def _count(table):
    with db.get_engine().connect() as c:
        return c.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()


def _seed_db():
    with db.get_engine().begin() as c:
        c.execute(text("DELETE FROM forecast_daily"))
        c.execute(text("DELETE FROM forecast_history"))
        c.execute(text("DELETE FROM observation"))
    db.upsert_forecast([
        _row("2026-12-17", high=8), _row("2026-12-18", high=1, day="小雪"),
        _row("2026-12-19", high=3),
    ])
    db.insert_forecast_history([
        {**_row("2026-12-17"), "fetched_date": "2026-12-17 18:41", "lead_days": 0},
        {**_row("2026-12-18", high=1, day="小雪"),
         "fetched_date": "2026-12-17 18:41", "lead_days": 1},
    ])


# ============================================================
# 1. 空库：必须明确报错，不静默出一张空图
# ============================================================
print("\n[1] 空库报错")
with db.get_engine().begin() as c:
    c.execute(text("DELETE FROM forecast_daily"))
try:
    main.run_offline()
    raised = None
except Exception as exc:                                        # noqa: BLE001
    raised = exc
check("空库抛异常", raised is not None, "未抛异常")
check("异常说明要先联网跑一次",
      raised is not None and "先联网跑一次" in str(raised),
      f"实际 {str(raised) if raised else ''}")


# ============================================================
# 2. 正常离线重跑
# ============================================================
print("\n[2] 正常离线重跑")
_seed_db()
before_daily = _count("forecast_daily")
before_hist = _count("forecast_history")

res = main.run_offline()

check("不写 forecast_daily（行数不变）", _count("forecast_daily") == before_daily,
      f"重跑前 {before_daily}，重跑后 {_count('forecast_daily')}")
check("不写 forecast_history（行数不变）", _count("forecast_history") == before_hist,
      f"重跑前 {before_hist}，重跑后 {_count('forecast_history')}")
check("结果标记 offline_replay=True", res["offline_replay"] is True,
      f"实际 {res['offline_replay']}")
check("clean_report 标记 offline_replay", res["clean_report"].get("offline_replay") is True)
check("clean_report 记录继承来源",
      res["clean_report"].get("inherited_from") == "2026-12-17 18:41:00",
      f"实际 {res['clean_report'].get('inherited_from')}")
check("不伪造本次清洗条数（raw 不出现）", "raw" not in res["clean_report"],
      f"实际 {list(res['clean_report'])}")
check("产出三张基础图",
      set(res["charts"]) >= {"temp_trend", "weather_pie", "advice_bar"},
      f"实际 {list(res['charts'])}")
check("result.json 已落盘", (config.OUTPUT_DIR / "result.json").exists())

# 建议必须基于库里的数据算出，不是空列表
check("离线也能出建议", len(res["advice"]) == 3, f"实际 {len(res['advice'])}")
check("建议含小雪日", any(a["day_text"] == "小雪" for a in res["advice"]),
      f"实际 {[a['day_text'] for a in res['advice']]}")
check("小雪日判出雨雪", any("雨雪" in a["tags"] for a in res["advice"]),
      f"实际 {[a['tags'] for a in res['advice']]}")


# ============================================================
# 3. 离线读回预警：不因离线把预警抹掉
# ============================================================
print("\n[3] 离线读回预警")
_seed_db()
db.insert_observation({
    "station_id": "57083", "obs_time": "2026/12/17 18:00",
    "temperature": 4.8, "humidity": 60.0, "pressure": 1010.0,
    "wind_text": "南风2级",
    "alarm_json": [{"id": "a1", "title": "河南省气象台发布暴雪蓝色预警",
                    "signaltype": "暴雪", "signallevel": "蓝色", "severity": "BLUE",
                    "effective": "2026/12/17 10:00"}],
    "fetched_at": "2026-12-17 18:41:00",
})
res = main.run_offline()
check("离线结果带预警", res["alarms"]["n"] == 1, f"实际 {res['alarms']['n']}")
check("预警类型正确", res["alarms"]["alarms"][0]["type"] == "暴雪",
      f"实际 {res['alarms']['alarms']}")
check("预警挂到小雪日（12-18）", "预警:暴雪" in [
    t for a in res["advice"] if a["date"] == "2026-12-18" for t in a["tags"]],
      f"实际 {[(a['date'], a['tags']) for a in res['advice']]}")

# 观测表里没有预警时，离线不报错、按无预警处理
with db.get_engine().begin() as c:
    c.execute(text("DELETE FROM observation"))
res = main.run_offline()
check("无观测记录时按无预警处理", res["alarms"]["n"] == 0, f"实际 {res['alarms']}")
check("无预警时不抛异常", res["alarms"]["headline"] == "当前无官方预警")


# ============================================================
# 4. 离线与联网后半段必须一致（同一份 _finish）
# ============================================================
print("\n[4] 两条路径建议口径一致")
_seed_db()
with db.get_engine().begin() as c:
    c.execute(text("DELETE FROM observation"))
res_off = main.run_offline()

# 构造一个假联网结果：同样的 df，走 _finish
df = db.load_forecast()
res_on = main._finish("57083", df, "郑州", {}, [], "2026-12-17 20:00:00",
                      offline_replay=False)

check("两条路径建议完全相同", res_off["advice"] == res_on["advice"],
      "离线与联网的建议不一致，说明 _finish 没真正共用")
check("两条路径 summary 相同", res_off["summary"] == res_on["summary"])
check("两条路径漂移结论相同",
      res_off["drift"]["summary"] == res_on["drift"]["summary"])
check("两条路径图表集合相同", set(res_off["charts"]) == set(res_on["charts"]),
      f"离线 {set(res_off['charts'])} vs 联网 {set(res_on['charts'])}")
check("只有 offline_replay 标记不同",
      res_off["offline_replay"] is True and res_on["offline_replay"] is False)


print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

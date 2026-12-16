"""
[INPUT]: 依赖 fetcher/db/clean/advice/analyze 五个同目录模块
[OUTPUT]: 导出 run_once() 完成一次"采集→清洗→入库→出图→出建议"，并可作为脚本直接运行
[POS]: topic1_weather 的编排入口。它不含业务细节，只按固定顺序串联各层；定时调度与 CLI 都调用 run_once
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import json
import sys
from datetime import datetime
from pathlib import Path

# 允许 `python src/main.py` 与 `python -m src.main` 两种调用方式
sys.path.insert(0, str(Path(__file__).resolve().parent))
# common/ 是三课题共用模块，不在 src 下，必须单独加进搜索路径
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))

import chart_export
import advice as advice_mod
import analyze
import clean
import config
import db
import fetcher


def run_once(station: str = config.STATION_ID) -> dict:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[1/5] 抓取 7 天预报 station={station}")
    raw = fetcher.fetch_forecast(station)
    city = raw["location"]["name"]
    print(f"      站点 {city}，返回 {len(raw['daily'])} 天")

    print("[2/5] 清洗")
    df, report = clean.clean_daily(raw["daily"], city)
    print(f"      原始 {report['raw']} → 有效 {report['clean']}，"
          f"补插 {report['filled_missing_temp']} 个温度值，"
          f"剔除越界 {report['dropped_out_of_range']}")

    print("[3/5] 入库")
    db.init_schema()
    rows = df.to_dict("records")
    for r in rows:
        r["station_id"] = station
        r["fetched_at"] = now
    n = db.upsert_forecast(rows)
    print(f"      写入 forecast_daily {n} 行（幂等，重复跑不增行）")

    # 实时观测与预警单独存一张表，失败不阻断主流程
    try:
        obs = fetcher.fetch_now(station)
        now_node = obs.get("now") or {}
        db.insert_observation({
            "station_id": station,
            "obs_time": obs.get("lastUpdate"),
            "temperature": _num(now_node.get("temperature")),
            "humidity": _num(now_node.get("humidity")),
            "pressure": _num(now_node.get("pressure")),
            "wind_text": f"{now_node.get('windDirection', '')}{now_node.get('windScale', '')}",
            "alarm_json": obs.get("alarm") or [],
            "fetched_at": now,
        })
        alarms = obs.get("alarm") or []
        print(f"      实时 {now_node.get('temperature')}℃，预警 {len(alarms)} 条")
    except Exception as exc:                                   # noqa: BLE001
        print(f"      [警告] 实时观测失败，跳过：{exc}")

    print("[4/5] 生成图表")
    charts = {
        "temp_trend": analyze.render_temp_trend(df),
        "weather_pie": analyze.render_weather_pie(df),
    }

    print("[5/5] 生成出行建议")
    adv = advice_mod.build_advice(df)
    charts["advice_bar"] = analyze.render_advice_bar(adv)
    summary = advice_mod.summarize(adv)

    # 离线化是否真的成功，必须写进 result.json：
    # 图表断网白屏是交付事故，而这个状态原先只存在于"有没有 assets/echarts.min.js"里，
    # 没人会去看。落进 result.json 才能在报告与答辩时被检查。
    offline = chart_export.offline_status(config.OUTPUT_DIR)
    if not offline["offline_ready"]:
        print(f"      [警告] 离线化失败，HTML 将依赖 CDN：{offline['cdn_dependent'] or '缺少 assets/echarts.min.js'}")

    result = {"city": city, "generated_at": now, "clean_report": report,
              "offline_ready": offline["offline_ready"], "offline": offline,
              "advice": adv, "summary": summary, "charts": charts}
    out = config.OUTPUT_DIR / "result.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"      结果已写 {out}")

    print("\n===== 出行建议 =====")
    print(f"最佳：{summary['best_day']['date']} {summary['best_day']['day_text']} "
          f"{summary['best_day']['high']}℃/{summary['best_day']['low']}℃ "
          f"评分 {summary['best_day']['score']}")
    print(f"最差：{summary['worst_day']['date']} {summary['worst_day']['day_text']} "
          f"评分 {summary['worst_day']['score']}")
    if summary["rain_days"]:
        print(f"需带伞：{', '.join(summary['rain_days'])}")
    return result


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":
    run_once()

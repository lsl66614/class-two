"""
[INPUT]: 依赖 fetcher/db/clean/advice/analyze/drift 六个同目录模块；依赖 common/chart_export 读离线化状态
[OUTPUT]: 导出 run_once() 完成一次"采集→清洗→入库→出图→出建议→漂移分析"，并可作为脚本直接运行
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
import logger as logger_mod
import advice as advice_mod
import analyze
import clean
import config
import db
import drift
import fetcher

# 超过这个时长没出新结果，就认为数据陈旧（调度没在跑，或接口一直失败）
STALE_HOURS = 12


log = logger_mod.setup("weather.main")


def run_once(station: str = config.STATION_ID) -> dict:
    now_dt = datetime.now()
    now = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    fetched_date = now_dt.strftime("%Y-%m-%d")

    log.info(f"[1/6] 抓取 7 天预报 station={station}")
    raw = fetcher.fetch_forecast(station)
    city = raw["location"]["name"]
    log.info(f"      站点 {city}，返回 {len(raw['daily'])} 天")

    log.info("[2/6] 清洗")
    df, report = clean.clean_daily(raw["daily"], city)
    log.info(f"      原始 {report['raw']} → 有效 {report['clean']}，"
             f"补插 {report['filled_missing_temp']} 个温度值，"
             f"剔除越界 {report['dropped_out_of_range']}")

    log.info("[3/6] 入库")
    db.init_schema()
    rows = df.to_dict("records")
    for r in rows:
        r["station_id"] = station
        r["fetched_at"] = now
    n = db.upsert_forecast(rows)
    log.info(f"      写入 forecast_daily {n} 行（幂等，重复跑不增行）")

    # 同一批数据再追加一份进历史表：快照表会被覆盖，历史表不会。
    # 没有这一步，漂移分析永远只能看到"最后一次预报"，无从比较。
    hist_rows = []
    for r in rows:
        hist_rows.append({
            **r,
            "fetched_date": fetched_date,
            "lead_days": _lead_days(r["forecast_date"], fetched_date),
        })
    h = db.insert_forecast_history(hist_rows)
    log.info(f"      追加 forecast_history {h} 行（不覆盖，供漂移分析）")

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
        pruned = db.prune_observation(station)
        alarms = obs.get("alarm") or []
        log.info(f"      实时 {now_node.get('temperature')}℃，预警 {len(alarms)} 条"
                 + (f"，清理旧观测 {pruned} 行" if pruned else ""))
    except Exception as exc:                                   # noqa: BLE001
        log.warning("实时观测失败，跳过：%s", exc)

    log.info("[4/6] 生成图表")
    charts = {
        "temp_trend": analyze.render_temp_trend(df),
        "weather_pie": analyze.render_weather_pie(df),
    }

    log.info("[5/6] 生成出行建议")
    adv = advice_mod.build_advice(df)
    charts["advice_bar"] = analyze.render_advice_bar(adv)
    summary = advice_mod.summarize(adv)

    log.info("[6/6] 预报漂移分析")
    dr = drift.analyze(station)
    if dr["ready"]:
        charts["forecast_drift"] = dr["chart"]
        log.info(f"      {dr['summary']['headline']}")
    else:
        # 只有一次采集时这是正常状态，不是错误——明确说出来，不静默跳过
        log.info(f"      跳过：{dr['reason']}")

    # 离线化是否真的成功，必须写进 result.json：
    # 图表断网白屏是交付事故，而这个状态原先只存在于"有没有 assets/echarts.min.js"里，
    # 没人会去看。落进 result.json 才能在报告与答辩时被检查。
    offline = chart_export.offline_status(config.OUTPUT_DIR)
    if not offline["offline_ready"]:
        log.warning("离线化失败，HTML 将依赖 CDN：%s",
                    offline["cdn_dependent"] or "缺少 assets/echarts.min.js")

    # 数据陈旧检查：调度停了或接口连续失败时，result.json 会一直停在上一次，
    # 而读它的人看不出来。用上次的 generated_at 判断，把结论写进新结果。
    stale = _check_stale()

    result = {"city": city, "generated_at": now,
              "clean_report": report,
              "offline_ready": offline["offline_ready"], "offline": offline,
              "stale": stale["stale"], "stale_info": stale,
              "advice": adv, "summary": summary,
              "drift": dr, "charts": charts}
    out = config.OUTPUT_DIR / "result.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info(f"      结果已写 {out}")

    log.info("===== 出行建议 =====")
    log.info(f"最佳：{summary['best_day']['date']} {summary['best_day']['day_text']} "
             f"{summary['best_day']['high']}℃/{summary['best_day']['low']}℃ "
             f"评分 {summary['best_day']['score']}")
    log.info(f"最差：{summary['worst_day']['date']} {summary['worst_day']['day_text']} "
             f"评分 {summary['worst_day']['score']}")
    if summary["rain_days"]:
        log.info(f"需带伞：{', '.join(summary['rain_days'])}")
    return result


def _check_stale() -> dict:
    """读上一次 result.json 的 generated_at，判断数据是否已陈旧。

    必须在覆盖写之前调用——覆盖之后就只剩"刚刚生成"了，永远不陈旧。
    首次运行没有旧文件，按"不陈旧"处理（无基线可比）。
    """
    path = config.OUTPUT_DIR / "result.json"
    if not path.exists():
        return {"stale": False, "previous_generated_at": None,
                "age_hours": None, "threshold_hours": STALE_HOURS,
                "note": "首次运行，无历史结果可比"}
    try:
        prev = json.loads(path.read_text(encoding="utf-8")).get("generated_at")
        prev_dt = datetime.strptime(prev, "%Y-%m-%d %H:%M:%S")
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return {"stale": False, "previous_generated_at": None,
                "age_hours": None, "threshold_hours": STALE_HOURS,
                "note": "上次 result.json 无法解析，跳过陈旧判断"}

    age = (datetime.now() - prev_dt).total_seconds() / 3600
    is_stale = age > STALE_HOURS
    if is_stale:
        log.warning("数据陈旧：上次生成于 %s，距今 %.1f 小时（阈值 %s 小时）——检查调度器是否在跑",
                    prev, age, STALE_HOURS)
    return {"stale": is_stale,
            "previous_generated_at": prev,
            "age_hours": round(age, 1),
            "threshold_hours": STALE_HOURS,
            "note": "数据陈旧，调度可能已停止" if is_stale else "数据新鲜"}


def _lead_days(forecast_date: str, fetched_date: str) -> int | None:
    """提前几天做出的这次预报。任一侧日期坏掉就返回 None，不猜。"""
    try:
        a = datetime.strptime(forecast_date, "%Y-%m-%d")
        b = datetime.strptime(fetched_date, "%Y-%m-%d")
    except (ValueError, TypeError):
        return None
    return (a - b).days


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":
    run_once()

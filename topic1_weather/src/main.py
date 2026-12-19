"""
[INPUT]: 依赖 fetcher/db/clean/advice/analyze/drift 六个同目录模块；依赖 common/chart_export 读离线化状态
[OUTPUT]: 导出 run_once()（联网）与 run_offline()（不联网重出图）；
           两条路径共用 _finish() 做收尾，结果写 output/result.json
[POS]: topic1_weather 的编排入口。它不含业务细节，只按固定顺序串联各层；
       定时调度与 CLI 都调用 run_once，离线重跑调用 run_offline
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import json
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

# 允许 `python src/main.py` 与 `python -m src.main` 两种调用方式
sys.path.insert(0, str(Path(__file__).resolve().parent))
# common/ 是三课题共用模块，不在 src 下，必须单独加进搜索路径
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))

import chart_export
import logger as logger_mod
import advice as advice_mod
import alarm as alarm_mod
import analyze
import clean
import config
import db
import drift
import fetcher

# 超过这个时长没出新结果，就认为数据陈旧（调度没在跑，或接口一直失败）。
# 阈值由采集周期推导，见 config.STALE_HOURS——写死 12 会与 cron 的 12 小时间隔撞在边界上。
STALE_HOURS = config.STALE_HOURS


log = logger_mod.setup("weather.main")


def run_once(station: str = config.STATION_ID) -> dict:
    """联网跑一次完整流程：采集 → 清洗 → 入库 → 出图 → 建议 → 漂移。

    采集失败直接抛给调用方：定时调度层负责吞异常并记日志，
    CLI 则应该让用户看到失败，不该假装成功。
    """
    now_dt = datetime.now()
    now = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    # 采集时次精确到分钟：同一天 07:00 与 19:00 两次采集要各留一行，
    # 只精确到日会让后一次把前一次 UPDATE 掉，漂移分析永远凑不齐两个版本。
    fetch_slot = now_dt.strftime("%Y-%m-%d %H:%M")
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
    if report.get("all_dates_bad"):
        # 平台改了日期格式才会这样：温度/风字段都齐，唯独日期把全部行剔光。
        # 不报警的话这轮会静默产出空库，报告显示「有效 0 条」而无人知道为什么。
        log.error("      **全部行的日期都解析失败**（原始 %d 条，日期坏 %d）——"
                  "疑似平台改了日期格式（如「2026年12月18日」），本轮产出为空，"
                  "请人工核对接口返回格式后调整 clean.py 的日期解析",
                  report["raw"], report["dropped_invalid_date"])
    if report.get("missing_field"):
        log.warning("      接口缺字段 %d 行（%s 已兜底为空串）——接口可能改版，"
                    "请核对 fetcher 的字段清单",
                    report["missing_field"],
                    ", ".join(c for c in ("dayWindDirection", "dayWindScale",
                                         "nightWindDirection", "nightWindScale")))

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
            "fetched_date": fetch_slot,
            "lead_days": _lead_days(r["forecast_date"], fetched_date),
        })
    h = db.insert_forecast_history(hist_rows)
    log.info(f"      追加 forecast_history {h} 行（时次 {fetch_slot}，不覆盖）")

    # 实时观测与预警单独存一张表，失败不阻断主流程。
    # obs_alarms 提到 try 外面：预警要进 result.json，采集失败时它必须是空列表
    # 而不是未定义名字——否则第 5 步引用它会 NameError。
    obs_alarms: list = []
    try:
        obs = fetcher.fetch_now(station)
        now_node = obs.get("now") or {}
        obs_alarms = obs.get("alarm") or []
        db.insert_observation({
            "station_id": station,
            "obs_time": obs.get("lastUpdate"),
            "temperature": _num(now_node.get("temperature")),
            "humidity": _num(now_node.get("humidity")),
            "pressure": _num(now_node.get("pressure")),
            "wind_text": f"{now_node.get('windDirection', '')}{now_node.get('windScale', '')}",
            "alarm_json": obs_alarms,
            "fetched_at": now,
        })
        pruned = db.prune_observation(station)
        log.info(f"      实时 {now_node.get('temperature')}℃，预警 {len(obs_alarms)} 条"
                 + (f"，清理旧观测 {pruned} 行" if pruned else ""))
    except Exception as exc:                                   # noqa: BLE001
        log.warning("实时观测失败，跳过：%s", exc)

    return _finish(station, df, city, report, obs_alarms, now,
                   offline_replay=False)


def run_offline(station: str = config.STATION_ID) -> dict:
    """不联网，从快照表读回已采集的预报重出图。

    为什么需要它：改一张图的样式、调一条规则、换个配色，都不该重新联网——
    数据源有 WAF 与 3 秒冷却，反复抓既慢又有风险，而且同一批数据重抓会
    在 forecast_history 里多出一个时次，把漂移图搅乱。

    与联网路径的三点差异，必须诚实标注，不能假装刚抓过：
      1. clean_report 不重算，继承上一次真实采集的统计（本次没清洗任何东西）；
      2. 不写 forecast_daily / forecast_history（本次没有新数据）；
      3. result.json 标 offline_replay=True 与 inherited_from=真实采集时间。
    """
    log.info("[1/6] 离线模式：从 forecast_daily 读回已采集的预报，不联网")
    db.init_schema()
    df = db.load_forecast(station)
    if df.empty:
        raise RuntimeError(
            "forecast_daily 为空，没有可重放的预报。先联网跑一次 main.py")

    city = df["city"].dropna().iloc[0] if "city" in df.columns and not df.empty \
        else "未知"
    origin = db.last_fetched_at(station)
    log.info(f"      读入 {len(df)} 天预报，数据继承自 {origin or '未知时间'}")

    # 采集口径继承上一次真实采集的统计。本次没有采集，硬造"清洗 7 条"是撒谎。
    report = {}
    prev_file = config.OUTPUT_DIR / "result.json"
    if prev_file.exists():
        try:
            prev = json.loads(prev_file.read_text(encoding="utf-8"))
            report = prev.get("clean_report") or {}
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("      旧 result.json 读不出来（%s），采集口径留空", exc)
    report = dict(report)
    report["offline_replay"] = True
    report["inherited_from"] = origin
    report["note"] = f"采集口径继承自真实采集 {origin or '无'}；本次未联网"

    # 离线模式不重抓观测，但上一次的预警仍有效（预警有效期通常数小时）。
    # 从库里的最近一条观测读回，让离线出图也带预警，不因离线就把预警抹掉。
    obs_alarms = _last_alarms(station)
    if obs_alarms:
        log.info(f"      读回上次观测的 {len(obs_alarms)} 条预警")

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return _finish(station, df, city, report, obs_alarms, now,
                   offline_replay=True)


def _last_alarms(station: str) -> list:
    """从最近一条观测读回预警数组。读不到就返回空列表，不报错。"""
    try:
        with db.get_engine().connect() as conn:
            row = conn.execute(text("""
                SELECT alarm_json FROM observation
                WHERE station_id = :station ORDER BY id DESC LIMIT 1
            """), {"station": station}).fetchone()
        if not row or not row[0]:
            return []
        return json.loads(row[0]) or []
    except Exception as exc:                                   # noqa: BLE001
        log.warning("读回上次预警失败，按无预警处理：%s", exc)
        return []


def _finish(station: str, df, city: str, report: dict, obs_alarms: list,
            now: str, offline_replay: bool) -> dict:
    """两条路径共用的收尾：出图 → 出建议 → 漂移 → 写 result.json。

    抽出来的理由：联网与离线只在前半段不同（数据从哪来），
    后半段必须逐字一致——否则离线重跑出来的图与联网跑出来的图会不一样，
    那"离线只重出图"就失去意义了。
    """
    log.info("[4/6] 生成图表")
    charts = {
        "temp_trend": analyze.render_temp_trend(df),
        "weather_pie": analyze.render_weather_pie(df),
    }

    log.info("[5/6] 生成出行建议")
    adv = advice_mod.build_advice(df)

    # 官方预警并入建议。必须在 summarize 之前做：预警会改 score，
    # 而最佳/最差日是从 score 里选的。先汇总再并预警，最差日就还是规则层的结论。
    alarms = alarm_mod.parse_alarms(obs_alarms)
    adv, alarm_summary = alarm_mod.apply(alarms, df, adv)
    if alarms:
        log.info(f"      官方预警：{alarm_summary['headline']}")
        if alarm_summary["conflict"]:
            # 官方说暴雪、预报里却一条降水都没有——这种矛盾必须显眼，
            # 否则 result.json 里写着"适宜出行"，而气象台正在发暴雪预警。
            log.warning("      口径冲突：%d 条预警未能对应到任何预报日，"
                        "预报可能未反映实际天气，请以官方预警为准",
                        len(alarm_summary["unmatched"]))
    else:
        log.info("      官方预警：无")

    charts["advice_bar"] = analyze.render_advice_bar(adv)
    summary = advice_mod.summarize(adv)

    log.info("[6/6] 预报漂移分析")
    dr = drift.analyze(station)
    if dr["ready"]:
        charts["forecast_drift"] = dr["chart"]
        log.info(f"      {dr['summary']['headline']}")
        if dr.get("sources", {}).get("has_demo"):
            log.warning("      注意：漂移数据含 %d 个**演示时次**（source=demo），"
                        "不是真实采集，报告需声明", dr["sources"]["demo"])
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
              "offline_replay": offline_replay,
              "clean_report": report,
              "offline_ready": offline["offline_ready"], "offline": offline,
              "stale": stale["stale"], "stale_info": stale,
              "alarms": alarm_summary,
              "advice": adv, "summary": summary,
              "drift": dr, "charts": charts}
    # 写盘前把图表路径折成相对项目根：result.json 会随交付包发给别人，
    # 绝对路径到那台机器上指不到任何东西。图表本身仍用绝对路径渲染与读回，
    # 只有落进 JSON 的这一份是相对的（见 chart_export.portable）。
    result["charts"] = {k: chart_export.portable(v) if v else v
                        for k, v in charts.items()}
    if dr.get("chart"):
        result["drift"] = {**dr, "chart": chart_export.portable(dr["chart"])}
    out = config.OUTPUT_DIR / "result.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info(f"      结果已写 {out}")

    # 报告紧跟结果生成：它只读 result.json，不重算任何数字。
    # 放在这里而不是单独的步骤，是为了保证 result.json 与 report.md 永远同步——
    # 分两次手动跑，很容易出现报告比结果旧一个版本的情况。
    try:
        import report as report_mod
        rp = report_mod.render_report(out)
        log.info(f"      报告已写 {rp}")
    except Exception as exc:                                   # noqa: BLE001
        # 报告失败不能拖垮主流程：result.json 才是数据源，报告是派生物
        log.warning("报告生成失败（不影响 result.json）：%s", exc)

    log.info("===== 出行建议 =====")
    if alarm_summary["n"]:
        log.info(f"官方预警：{alarm_summary['headline']}")
        for a in alarm_summary["alarms"]:
            log.info(f"  · {a['title']}")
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
    # --offline：不联网，从 forecast_daily 读回已采集数据重出图。
    # 改图样式、调规则、换配色时用它，不必为了一张图重新消耗采集配额。
    if "--offline" in sys.argv:
        run_offline()
    else:
        run_once()

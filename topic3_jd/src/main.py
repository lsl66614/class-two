"""
[INPUT]: 依赖 fetcher/db/clean/analyze 四个同目录模块；依赖 logger 装配日志；依赖 common/chart_export 读离线化状态
[OUTPUT]: 导出 run_once(keywords, pages, offline) 完成抓取→清洗→入库→出图，并可作为脚本运行
[POS]: topic3_jd 的编排入口。offline=True 时读 data/raw.jsonl 而非联网，供反复调参用；
       本层是唯一装配日志的地方，各层只取 logging.getLogger(__name__)。
       result.json 带 stale 字段，用于判断调度是否已停
[PROTOCOL]: 更新本头后同步检查 topic3_jd/CLAUDE.md
"""

import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# common/ 是三课题共用模块，不在 src 下，必须单独加进搜索路径
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))

import chart_export
import logger as logger_mod
import analyze
import clean
import config
import db
import fetcher
import health

log = logger_mod.setup("jd.main")

# 超过这个时长没出新结果，就认为数据陈旧（调度没在跑，或一直抓不到）
STALE_HOURS = 30


def _check_stale() -> dict:
    """读上一次 result.json 的 generated_at，判断数据是否已陈旧。

    必须在覆盖写之前调用——覆盖之后就只剩"刚刚生成"了，永远不陈旧。
    首次运行没有旧文件，按"不陈旧"处理（无基线可比）。
    阈值 30 小时而不是 12：本课题默认每天跑一次，用 12 小时会在两次调度之间
    误报陈旧（09:00 跑完，21:00 就报），那样的告警没人会看。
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


def run_once(keywords=None, pages: int = config.MAX_PAGES, offline: bool = False) -> dict:
    keywords = keywords or config.KEYWORDS
    fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # 必须在写 result.json 之前读旧值，否则永远读到"刚刚生成"
    stale = _check_stale()

    if offline:
        log.info("[1/4] 离线模式：读 data/raw.jsonl，不联网")
        all_rows = fetcher.load_raw()
    else:
        log.info("[0/4] 检查登录态")
        # 浏览器进程可能被用户关掉或机器重启；先重开一次（登录凭据常驻 .jdprofile）
        fetcher.ensure_session()
        if not fetcher.is_logged_in():
            # 先落状态再抛：SystemExit 在写 result.json 之前，不落状态的话
            # 外部只能看到 result.json 停在上次成功那天，看不出是被登录挡住了
            health.record_blocked("未检测到京东登录态", kind="login")
            raise SystemExit("未检测到京东登录态。请用浏览器登录一次京东，"
                             "登录凭据会常驻 .jdprofile；否则搜索页会返回"
                             "「访问频繁」空页。")
        log.info("      已登录")

        log.info("[1/4] 抓取 %d 个关键词，每个 %d 页", len(keywords), pages)
        all_rows = []
        for i, kw in enumerate(keywords):
            # 换关键词的间隔由本层负责：main 掌握关键词清单，fetcher 只管单个关键词内部翻页。
            # 第一个关键词之前不需要等——上一轮请求距今已经远超阈值。
            if i:
                log.debug("      换关键词，冷却 %s 秒", config.KEYWORD_INTERVAL_SEC)
                time.sleep(config.KEYWORD_INTERVAL_SEC)
            log.info("  %s", kw)
            try:
                rows = fetcher.search_keyword(kw, pages)
            except fetcher.RiskBlocked as exc:
                # 风控是停手信号，不是继续翻页的理由：再打只会延长冷却窗口
                health.record_blocked(f"风控拦截：{exc}", kind="risk")
                raise SystemExit(f"京东搜索被风控拦截，已停止本轮：{exc}")
            all_rows.extend(rows)
            log.info("    小计 %d 条", len(rows))

        # 落盘后才能 --offline 重放本轮数据；不写这一步，--offline 永远是死的
        fetcher.save_raw(all_rows)
        health.record_ok(len(all_rows))

    log.info("[2/4] 清洗（原始 %d 条）", len(all_rows))
    df, report = clean.clean(all_rows)
    log.info("      有效 %d 条；无标题 %d、无价格 %d、越界 %d、重复 %d；无品牌 %d",
             report["clean"], report["drop_no_title"], report["drop_no_price"],
             report["drop_out_of_range"], report["drop_dup_sku"], report["no_brand"])
    log.info("      热度口径：评价数 %d、销量 %d、缺失 %d",
             report["heat_eval"], report["heat_sold"], report["heat_none"])
    log.info("      成色：全新 %d、二手 %d（品牌/系列/CPU 聚合只算全新）",
             report["new"], report["used"])

    log.info("[3/4] 入库")
    db.init_schema()
    n = db.upsert_items(df, fetched_at, report.get("sku_keyword_pairs"))
    log.info("      写入 jd_item %d 行（sku 唯一键幂等）", n)
    h = db.insert_price_history(df, fetched_at)
    log.info("      追加 jd_price_history %d 行（采集日 %s，同日重跑覆盖）",
             h, fetched_at[:10])

    log.info("[4/4] 聚合与出图")
    stats = db.query_stats()
    charts = {
        "scatter": analyze.render_price_comment_scatter(stats["items"]),
        "brand_bar": analyze.render_brand_bar(stats["by_brand"]),
        "ram_pie": analyze.render_ram_pie(stats["items"]),
        "value_top": analyze.render_value_top(stats["items"]),
        "price_trend": analyze.render_price_trend(stats["price_trend"]),
        "model_bar": analyze.render_model_bar(stats["by_model"]),
        "series_spread": analyze.render_series_spread(stats["series_spread"]),
        "keyword_bar": analyze.render_keyword_bar(stats["by_keyword"]),
        "price_change": analyze.render_price_change(stats["price_change"]),
    }
    for k, v in charts.items():
        log.info("      %s: %s", k, v or "（数据不足，跳过）")
    if not charts["price_trend"]:
        log.info("      走势图跳过：历史表只有 %d 个采集日，需至少 2 天才画得出趋势",
                 len(stats["price_trend"]))
    if not charts["price_change"]:
        log.info("      降价榜跳过：需同一商品在两个采集日都有记录（当前 %d 个采集日）",
                 len(stats["price_trend"]))

    # 离线化是否真的成功，必须写进 result.json：图表断网白屏是交付事故。
    # 局部变量不能叫 offline：那会遮蔽同名入参，让"本次是否离线跑"在函数后半段失真。
    off_status = chart_export.offline_status(config.OUTPUT_DIR)
    if not off_status["offline_ready"]:
        log.warning("      离线化失败，HTML 将依赖 CDN：%s",
                    off_status["cdn_dependent"] or "缺少 assets/echarts.min.js")

    result = {
        "generated_at": fetched_at,
        "clean_report": report,
        "offline_ready": off_status["offline_ready"], "offline": off_status,
        "stale": stale["stale"], "stale_info": stale,
        # 运行健康度：区分「调度器死了」与「调度器活着但被登录态/风控挡住」
        "health": health.read_status(),
        "by_brand": stats["by_brand"].to_dict("records"),
        "by_series": stats["by_series"].to_dict("records"),
        "by_cpu": stats["by_cpu"].to_dict("records"),
        "by_model": stats["by_model"].to_dict("records"),
        "series_spread": stats["series_spread"].to_dict("records"),
        "by_keyword": stats["by_keyword"].to_dict("records"),
        "by_condition": stats["by_condition"].to_dict("records"),
        "price_trend": stats["price_trend"].to_dict("records"),
        "price_change": stats["price_change"].head(30).to_dict("records"),
        "item_count": int(len(stats["items"])),
        # 图表路径写盘前折成相对项目根：result.json 会随交付包发给别人，
        # 绝对路径到那台机器上指不到任何东西。上面日志里打印的仍是绝对路径。
        "charts": {k: chart_export.portable(v) if v else v
                   for k, v in charts.items()},
    }
    out = config.OUTPUT_DIR / "result.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("结果已写 %s", out)
    return result


if __name__ == "__main__":
    run_once(offline="--offline" in sys.argv)

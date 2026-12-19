"""
[INPUT]: 依赖 fetcher/db/clean/analyze 四个同目录模块；依赖 logger 装配日志；依赖 common/chart_export 读离线化状态
[OUTPUT]: 导出 expand_combos()、run_once(combos, max_pages, budget, cooldown, offline)；
          可作脚本运行，支持 --dry-run / --offline / --provinces / --breeds / --pages / --budget / --cooldown；
          result.json 含 by_breed_prov（同品种跨省）与 price_bins_by_breed（品种级分箱）
[POS]: topic2_market 的编排入口。「品种 × 省份」组合在此展开，按请求预算分轮次采集；
       被预算或 503 打断的组合记断点续抓，不从头重来。连续 network_error 达
       NETWORK_MAX_RETRIES 或连续 structure_changed 达 STRUCTURE_MAX_STREAK 即 interrupted
       退出、断点保留；网络重试不 bump_round；http_error 只跳该组合。各层保持无状态；
       本层是唯一装配日志的地方，各层只取 logging.getLogger(__name__)
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
# common/ 是三课题共用模块，不在 src 下，必须单独加进搜索路径
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))

import chart_export
import logger as logger_mod
import analyze
import checkpoint
import clean
import config
import db
import fetcher

log = logger_mod.setup("market.main")

# 超过这个时长没出新结果，就认为数据陈旧（调度没在跑，或一直撞 503）
STALE_HOURS = 30


def _check_stale(offline: bool = False) -> dict:
    """判断数据是否陈旧，基准是**最后一次真实采集**，不是 result.json 的生成时间。

    2026-12-18 修正：原先读旧 result.json 的 `generated_at`，而 `--offline`
    每次重放都会把它刷新成"刚才"。连着跑三次离线重放，调度停摆三天也报
    "数据新鲜"——陈旧检测在唯一需要它的场景里失效。
    库里的 `fetched_at` 只在真实写入时更新（与 `db.last_fetched_at` 的注释同一逻辑），
    以它为基准，离线重放就洗不掉陈旧状态了。
    表还不存在（首次运行）时退回 result.json 的 generated_at 作备用来源。

    必须在本次写库之前调用——写完之后 MAX(fetched_at) 就是"刚刚"，永远不陈旧。
    首次运行两者皆无，按"不陈旧"处理（无基线可比）。
    阈值 30 小时而不是 12：惠农网一次完整采集要分多轮、跨几十分钟，
    且行情本身是日粒度，12 小时会在两次正常采集之间误报。
    """
    prev, source = None, None
    try:
        prev, source = db.last_fetched_at(), "库内 fetched_at"
    except Exception:                                     # noqa: BLE001
        # 表还不存在（首次运行，或库被清过）——退回 result.json，这不是错误路径
        prev = None
    if not prev:
        path = config.OUTPUT_DIR / "result.json"
        try:
            prev = json.loads(path.read_text(encoding="utf-8")).get("generated_at")
            source = "result.json generated_at（库表尚未建立）"
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            prev = None

    if not prev:
        return {"stale": False, "previous_generated_at": None,
                "age_hours": None, "threshold_hours": STALE_HOURS,
                "basis": "无", "offline_replay": offline,
                "note": "首次运行，无历史数据可比"}
    try:
        prev_dt = datetime.strptime(prev, "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return {"stale": False, "previous_generated_at": prev,
                "age_hours": None, "threshold_hours": STALE_HOURS,
                "basis": source, "offline_replay": offline,
                "note": "上次时间戳无法解析，跳过陈旧判断"}

    age = (datetime.now() - prev_dt).total_seconds() / 3600
    is_stale = age > STALE_HOURS
    if is_stale:
        log.warning("数据陈旧：最后一次真实采集于 %s，距今 %.1f 小时（阈值 %s 小时）"
                    "——检查调度器是否在跑", prev, age, STALE_HOURS)
    note = "数据陈旧，调度可能已停止" if is_stale else "数据新鲜"
    if offline:
        # 离线重放不产生新数据，这句话必须说明白，否则读者以为刚采过一轮
        note += f"（本次为离线重放，未联网；数据来自 {prev}）"
    return {"stale": is_stale,
            "previous_generated_at": prev,
            "age_hours": round(age, 1),
            "threshold_hours": STALE_HOURS,
            "basis": source, "offline_replay": offline,
            "note": note}

# 默认采集的省份：全国口径 + 主产区（苹果、土豆的产区高度重叠，共用一份即可）。
# 每增加一个省份就多「品种数」个组合，轮次随之增加，不要一次铺满全国 34 个。
DEFAULT_PROVINCES = ["全国", "山东", "陕西", "甘肃", "山西", "河南", "辽宁", "新疆"]


def expand_combos(categories: list[str] | None = None,
                  provinces: list[str] | None = None,
                  breeds: list[str] | None = None) -> list[dict]:
    """展开「品类 × 品种 × 省份」组合。

    每个组合在惠农网上有**独立的 5 页免费额度**与独立的声明总数，
    所以遍历组合是合法扩大样本的手段，不是绕过限制——第 6 页的登录墙对每个组合照样存在。

    categories 为空时取 config.CATEGORIES 的全部品类（苹果 + 土豆）。
    方案原文举例「苹果、土豆」，两个品类各有独立的品种表与独立配额，
    因此跨品类展开比单品类多一倍样本，且能回答「同为产地，苹果和土豆的价差结构是否一样」。
    breeds 只在**单品类**时生效；多品类时各自取自己的全部品种（品种名跨品类不通用）。

    返回 [{category, breed, breed_id, prov, prov_id}]，全国排最前：
    它覆盖所有产区、抓到的省份最多，是最有价值的一批数据。
    """
    categories = categories or list(config.CATEGORIES.keys())
    provinces = provinces or DEFAULT_PROVINCES
    ordered_provs = sorted(provinces, key=lambda p: (p != "全国", provinces.index(p)))

    combos = []
    for category in categories:
        breed_map = config.BREEDS.get(category, {})
        if not breed_map:
            log.warning("品类 %s 没有品种表（config.BREEDS），跳过", category)
            continue
        # 单品类时才允许用 breeds 参数筛选；多品类下品种名不通用，各取全部
        cat_breeds = breeds if (breeds and len(categories) == 1) else list(breed_map.keys())
        for breed in cat_breeds:
            bid = breed_map.get(breed)
            if bid is None:
                log.warning("品类 %s 没有品种 %s，跳过", category, breed)
                continue
            for prov in ordered_provs:
                combos.append({
                    "category": category,
                    "breed": breed,
                    "breed_id": bid,
                    "prov": prov,
                    "prov_id": config.PROVINCES[prov],
                })
    return combos


def _top_city_per_category(by_city, top: int) -> list[dict]:
    """每个品类各取前 top 个城市。

    不能直接 head(15)：by_city 已按品类分组，直接截断等于只留排在前面的品类。
    实测踩过——苹果样本远多于土豆，head(15) 出来的 15 行全是苹果，
    土豆的城市一个都不剩，报告里那张表就成了「苹果高价城市榜」，
    而它标称的是「高价城市 TOP」。
    """
    if by_city is None or by_city.empty:
        return []
    if "品类" not in by_city.columns:
        return by_city.head(top).to_dict("records")
    parts = [g.head(top) for _, g in by_city.groupby("品类", sort=False)]
    return pd.concat(parts, ignore_index=True).to_dict("records")


def run_once(combos: list[dict] | None = None, max_pages: int | None = None,
             budget: int | None = None, cooldown: int | None = None,
             offline: bool = False) -> dict:
    """跑一轮完整流程：采集 → 清洗 → 入库 → 出图。

    组合数 × 页数远超单窗口配额（实测约 10 个请求/窗口），所以采集是**分轮次**的：
    每轮打满 budget 就停下，冷却 cooldown 秒，再开下一轮。
    这样能把所有组合跑完，而不是撞一次 503 就整轮报废。

    offline=True 时不联网，从快照表读回已采集的报价直接重出图。
    只改图、不改抓取逻辑时用它——不必为了一张图重新消耗配额。
    """
    fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # 必须在本次写库/写 result.json 之前取值，否则基准会被自己刚写的值刷新
    stale = _check_stale(offline=offline)
    all_rows: list[dict] = []
    combo_report: list[dict] = []
    prev_summary = None       # 离线重放时用来继承采集轮次
    round_no = 1
    interrupted = False       # 本轮提前退出（连续网络中断/页面结构异常）——断点保留
    interrupt_reason = ""
    ck = None                 # 断点；只有联网路径才建

    if offline:
        log.info("[1/4] 离线模式：从 market_quote 读回已采集的报价，不联网")
        db.init_schema()
        df = db.load_snapshot()
        # 离线重放没有"本次采集"这件事。硬造统计是撒谎：
        # 把库里 440 行说成"本次清洗 440 条、换算 0 条"，读报告的人会以为刚抓了一轮。
        # 所以采集口径一律继承上一次真实采集留下的 result.json，并标注继承时间。
        report, combo_report, inherited, prev_summary = {}, [], None, None
        prev_file = config.OUTPUT_DIR / "result.json"
        if prev_file.exists():
            try:
                prev = json.loads(prev_file.read_text(encoding="utf-8"))
                report = prev.get("clean_report") or {}
                combo_report = prev.get("combos") or []
                prev_summary = prev.get("combo_summary") or None
                inherited = prev.get("generated_at")
            except (json.JSONDecodeError, OSError) as e:
                log.warning("      旧 result.json 读不出来（%s），采集口径留空", e)
        report = dict(report)
        report["offline_replay"] = True
        # 继承时间取**库里最新一行的 fetched_at**，不取上次 result.json 的 generated_at。
        # generated_at 每次重放都会刷新，连续 --offline 会把"继承自"写成"上一次重放"，
        # 链条与真实采集脱钩；fetched_at 只在真实写入时更新，是唯一干净的来源。
        origin = db.last_fetched_at() or report.get("inherited_from") or inherited
        report["inherited_from"] = origin
        report["note"] = (f"采集口径继承自真实采集 {origin or '无（首次运行，无历史可继承）'}")
        if origin:
            log.info("      采集口径继承自真实采集 %s", origin)
        log.info("      读入 %d 行", len(df))
    else:
        combos = combos or expand_combos()
        max_pages = max_pages or config.MAX_PAGES
        budget = budget or config.REQUEST_BUDGET
        cooldown = config.RATE_LIMIT_BACKOFF if cooldown is None else cooldown

        log.info("[1/4] 采集 %d 个组合（每组合最多 %d 页，每轮预算 %d 请求）",
                 len(combos), max_pages, budget)

        # 断点：一轮采集要跑 47-70 分钟，中途被打断的话 all_rows 里的数据会全丢。
        # 按采集日分区续抓——同一天重跑接着上次的进度，跨日则重新开始。
        ck = checkpoint.RunCheckpoint.load_or_new(fetched_at[:10])
        if ck.done or ck.rows:
            log.info("      %s", ck.restored_summary())
            round_no = ck.round_no
        all_rows = ck.rows            # 续上已落盘的行，避免重复抓

        # 边采边入库。原先整轮跑完才 upsert，一轮 79 组合实测 1 小时 43 分，
        # 这个窗口里进程被杀 / 机器休眠，rows.jsonl 保住了行但库里没有，必须续跑到完才落库。
        # 每个组合提交一次，把「已抓但没入库」的窗口缩到单组合。
        # upsert 按唯一键幂等，重复提交不产生重复行，所以这里的容错原则是
        # 「失败就继续采」——数据还在断点里，下一批提交会捎上，最后的整轮入库再兜一次。
        db.init_schema()

        def _ingest(rows: list[dict]) -> int:
            df_b, _ = clean.clean(rows)
            if df_b.empty:
                return 0
            db.upsert_quotes(df_b, fetched_at)
            db.insert_quote_history(df_b, fetched_at)
            return len(df_b)

        fetcher.reset_budget(budget)
        i = 0
        net_fail_streak = 0     # 连续网络中断次数（成功响应一次就清零）
        structure_streak = 0    # 连续 structure_changed 次数
        while i < len(combos):
            c = combos[i]
            key = checkpoint.combo_key(c)

            # 已完成的组合直接跳过，不花一个配额
            if ck.is_done(key):
                prev = ck.done[key]
                if not any(r["category"] == prev.get("category")
                           and r["breed"] == prev.get("breed") and r["prov"] == prev.get("prov")
                           for r in combo_report):
                    combo_report.append(dict(prev))
                i += 1
                continue

            if fetcher.budget_left() <= 0:
                log.info("  --- 预算用尽，冷却 %ds 后开第 %d 轮 ---", cooldown, round_no + 1)
                time.sleep(cooldown)
                fetcher.reset_budget(budget)
                round_no = ck.bump_round()
                continue        # 不开新组合，先把被打断的那个续完

            start = ck.start_page(key)
            log.info("  [%d/%d] %s/%s（cat=%s breed=%s prov=%s%s）",
                     i + 1, len(combos), c["breed"], c["prov"],
                     c["category"], c["breed_id"], c["prov_id"],
                     f" 从 p{start} 续" if start > 1 else "")

            prev = next((r for r in combo_report
                         if r["category"] == c["category"]
                         and r["breed"] == c["breed"] and r["prov"] == c["prov"]), None)
            if prev is None and start > 1:
                # 进程重启后的续抓：combo_report 只从 ck.done 重建，半截组合不在里面。
                # resume 条目带着被打断前累计的 got/declared/pages，用它把记录接上；
                # 否则这个组合的 got 只算重启之后的那部分，跟 declared 对不上。
                meta = ck.resume_meta(key)
                if meta:
                    prev = {"category": c["category"], "breed": c["breed"], "prov": c["prov"],
                            "got": int(meta.get("got", 0)),
                            "declared": meta.get("declared"),
                            "pages": int(meta.get("pages", start - 1)),
                            "stop_reason": "resumed"}
                    combo_report.append(prev)

            res = fetcher.crawl(c["category"], config.CATEGORIES[c["category"]],
                                c["breed"], c["breed_id"],
                                c["prov"], c["prov_id"],
                                max_pages=max_pages, start_page=start,
                                # 续抓前已累计的条数：crawl 用它判断是否已收满声明总数。
                                # 不传的话 len(all_rows) 只算本次续抓的行，reached_total
                                # 永远判不出来，会多打一页并被记成 no_data。
                                already_got=prev["got"] if prev else 0)

            if res["stop_reason"] != "network_error":
                net_fail_streak = 0

            if prev is not None:
                # 续抓：把这一轮的产出并进同一条组合记录，报告里仍是一个组合
                prev["got"] += len(res["rows"])
                prev["pages"] = max(prev["pages"], res["pages"])
                prev["stop_reason"] = res["stop_reason"]
                if res["declared_total"] is not None:
                    prev["declared"] = res["declared_total"]
            else:
                prev = {
                    "category": c["category"], "breed": c["breed"], "prov": c["prov"],
                    "got": len(res["rows"]), "declared": res["declared_total"],
                    "pages": res["pages"], "stop_reason": res["stop_reason"],
                }
                combo_report.append(prev)
            # 先落盘再判断是否被打断：被打断那批的 rows 同样有价值
            ck.append_rows(res["rows"])
            all_rows = ck.rows
            log.info("    小计 %d 条（声明 %s，%s，到第 %d 页）",
                     len(res["rows"]), res["declared_total"],
                     res["stop_reason"], res["pages"])

            # 每个组合提交一次入库。被打断的半截组合同样提交——那些行已经花掉配额了。
            # 失败不中断采集：数据仍在 rows.jsonl 里，游标没推进，下一批提交会捎上，
            # 收尾的整轮入库是最后一次兜底。为一时写库失败放弃后面几十个组合是本末倒置。
            try:
                n_flush = ck.commit(_ingest)
                if n_flush:
                    log.info("      增量入库 %d 条（累计已提交 %d/%d 行）",
                             n_flush, ck.flushed, len(all_rows))
            except Exception as e:            # noqa: BLE001 — 提交失败绝不能终止采集
                log.warning("      增量入库失败（%s: %s），行仍在断点里，稍后整轮入库兜底",
                            type(e).__name__, e)

            if res["stop_reason"] in ("rate_limited", "budget_exhausted", "network_error"):
                # 配额/网络打断：记下断点，先冷却再续抓。
                # 不冷却就 continue 会立刻撞下一个 503——实测这样连撞三次，
                # 每次都让封禁窗口重新计时，越重试越久。
                # 断点里带上该组合已累计的 got/declared/pages：进程重启后
                # combo_report 要靠它把半截组合的记录接回来（见上面的 resume_meta）。
                ck.mark_resume(key, max(1, res["pages"] + 1),
                               meta={"got": prev["got"], "declared": prev["declared"],
                                     "pages": prev["pages"]})
                if res["stop_reason"] == "network_error":
                    # 连续网络中断要封顶：旧实现没有上限，实测同一页连试 38 次、
                    # 耗了 83 分钟，最后靠外层超时才停。失败会按 120→240→480→600 退避。
                    net_fail_streak += 1
                    if net_fail_streak >= config.NETWORK_MAX_RETRIES:
                        log.error("  --- 连续 %d 次网络中断，退出本轮采集（断点保留，下次续抓）",
                                  net_fail_streak)
                        interrupted, interrupt_reason = True, "network_error"
                        break
                    wait = min(config.NETWORK_RETRY_WAIT * 2 ** (net_fail_streak - 1),
                               config.NETWORK_RETRY_WAIT_MAX)
                    log.info("  --- 网络中断（第 %d/%d 次），%ds 后从 %s 第 %d 页续抓 ---",
                             net_fail_streak, config.NETWORK_MAX_RETRIES, wait,
                             c["breed"], ck.start_page(key))
                elif res["stop_reason"] == "budget_exhausted":
                    wait = cooldown
                    log.info("  --- 本轮预算用尽，冷却 %ds 后从 %s 第 %d 页续抓 ---",
                             wait, c["breed"], ck.start_page(key))
                else:
                    wait = cooldown
                    log.info("  --- 命中配额限制，冷却 %ds 后从 %s 第 %d 页续抓 ---",
                             wait, c["breed"], ck.start_page(key))
                time.sleep(wait)
                fetcher.reset_budget(budget)
                if res["stop_reason"] != "network_error":
                    # 只有配额轮次才算「轮」：网络重试不是一轮，不该把 rounds 撑大
                    round_no = ck.bump_round()
                continue

            if res["stop_reason"] == "structure_changed":
                # 连续几个组合都是「0 条且无声明总数」基本可以断定改版或被拦截，
                # 别把剩下几十个组合的配额都喂进去。断点保留。
                structure_streak += 1
                if structure_streak >= config.STRUCTURE_MAX_STREAK:
                    log.error("  --- 连续 %d 个组合页面结构异常，疑似改版或拦截页，"
                              "退出本轮采集（断点保留）", structure_streak)
                    interrupted, interrupt_reason = True, "structure_changed"
                    break
            else:
                structure_streak = 0
            ck.mark_done(key, prev)
            i += 1

        log.info("[2/4] 清洗（原始 %d 条）", len(all_rows))
        df, report = clean.clean(all_rows)
        log.info("      有效 %d 条；无价格 %d、单位未知 %d、越界 %d、日期坏 %d；斤→公斤换算 %d 条",
                 report["clean"], report["drop_no_price"], report["drop_unknown_unit"],
                 report["drop_out_of_range"], report.get("drop_bad_date", 0),
                 report["converted"])
        if report.get("all_dates_bad"):
            # 平台改了日期格式才会这样：价格/单位/越界一步都没剔，唯独日期把全部行剔光。
            # 不报警的话这轮会静默产出空库，报告显示"有效 0 条"而无人知道为什么。
            log.error("      **全部行的日期都解析失败**（原始 %d 条，日期坏 %d）——"
                      "疑似平台改了日期格式（如「2026年12月18日」），本轮产出为空，"
                      "请人工核对页面格式后调整 clean.py 的日期解析",
                      report["raw"], report.get("drop_bad_date", 0))

        log.info("[3/4] 入库")
        db.init_schema()
        n = db.upsert_quotes(df, fetched_at)
        log.info("      写入 market_quote %d 行（唯一键幂等）", n)
        h = db.insert_quote_history(df, fetched_at)
        log.info("      追加 market_quote_history %d 行（采集日 %s，同日重跑覆盖）",
                 h, fetched_at[:10])
        # 数据已入库，断点使命结束。不清的话下次启动会跳过这些组合、直接空跑。
        # 放在入库之后而非采集之后：入库失败时断点还在，可以重试而不必重抓。
        # 提前退出（连续网络中断 / 结构异常）时不能清：那是下次续抓的唯一依据。
        if ck is not None and not interrupted:
            ck.purge()
            log.info("      断点已清除（本轮采集完整入库）")
        elif ck is not None:
            log.warning("      本轮提前退出（%s），断点保留：已完成 %d 个组合、"
                        "已落盘 %d 行；下次启动从断点续抓",
                        interrupt_reason, len(ck.done), len(ck.rows))

    log.info("[4/4] 聚合与出图")
    stats = db.query_stats()
    charts = {
        "prov_bar": analyze.render_prov_bar(stats["by_prov"]),
        "price_box": analyze.render_price_box(stats["all_prices"]),
        "city_top": analyze.render_city_top(stats["by_city"]),
        "product_bar": analyze.render_product_bar(stats["by_product"]),
        "dist_table": analyze.render_dist_table(stats["all_prices"]),
        # 品种级区间分布（官方「统计不同品种的价格区间分布」的完整落点）
        "breed_dist_table": analyze.render_breed_dist_table(stats["all_prices"]),
        "dist_pie": analyze.render_dist_pie(stats["all_prices"]),
        "price_trend": analyze.render_price_trend(stats["price_trend"]),
        # 跨品类（2026-12-17 升级）：单品类时这两张自动返回空串
        "category_bar": analyze.render_category_bar(stats["by_category"]),
        "cat_prov_bar": analyze.render_cat_prov_bar(stats["by_cat_prov"]),
        # 同品种跨省（2026-12-18）：剥离品种结构后的真地域差异
        "breed_prov_bar": analyze.render_breed_prov_bar(stats["by_breed_prov"]),
    }
    for k, v in charts.items():
        log.info("      %s: %s", k, v or "（数据不足，跳过）")
    if not charts["price_trend"]:
        n_days = (int(stats["price_trend"]["采集日"].nunique())
                  if not stats["price_trend"].empty else 0)
        log.info("      走势图跳过：历史表只有 %d 个采集日，需至少 2 天才画得出趋势", n_days)

    # 离线化是否真的成功，必须写进 result.json：图表断网白屏是交付事故
    off_status = chart_export.offline_status(config.OUTPUT_DIR)
    if not off_status["offline_ready"]:
        log.warning("      离线化失败，HTML 将依赖 CDN：%s",
                    off_status["cdn_dependent"] or "缺少 assets/echarts.min.js")

    total_rows = db.count_rows()
    summary = {
        "total_combos": len(combo_report),
        "combos_with_data": sum(1 for c in combo_report if c["got"] > 0),
        "combos_login_wall": sum(1 for c in combo_report if c["stop_reason"] == "login_wall"),
        "combos_no_data": sum(1 for c in combo_report if c["stop_reason"] == "no_data"),
        "combos_rate_limited": sum(1 for c in combo_report if c["stop_reason"] == "rate_limited"),
        # 2026-12-18 加：这三类以前会被吞进别的桶里，报告上看不出来
        "combos_http_error": sum(1 for c in combo_report
                                 if c["stop_reason"] == "http_error"),
        "combos_structure_changed": sum(1 for c in combo_report
                                        if c["stop_reason"] == "structure_changed"),
        "interrupted": interrupted,
        "rounds": round_no,
    }
    if offline and prev_summary:
        # 轮次是"这次采集花了几轮"，离线重放没采过，只能用继承来的值。
        # 不继承的话会报 rounds=1，读的人会以为一轮就抓完了。
        summary["rounds"] = prev_summary.get("rounds", round_no)
        summary["interrupted"] = prev_summary.get("interrupted", False)
    result = {
        "generated_at": fetched_at,
        "clean_report": report,
        "combos": combo_report,
        "combo_summary": summary,
        "db_total_rows": total_rows,
        "coverage": stats["coverage"],
        "offline_ready": off_status["offline_ready"], "offline": off_status,
        "stale": stale["stale"], "stale_info": stale,
        "by_prov": stats["by_prov"].to_dict("records"),
        "by_product": stats["by_product"].to_dict("records"),
        "by_category": stats["by_category"].to_dict("records"),
        "by_cat_prov": stats["by_cat_prov"].to_dict("records"),
        "by_breed_prov": stats["by_breed_prov"].to_dict("records"),
        "by_city_top": _top_city_per_category(stats["by_city"], 15),
        "price_bins": analyze.price_bins_by_category(stats["all_prices"]),
        # 品种级分箱：方案要求统计「不同品种」的价格区间分布
        "price_bins_by_breed": analyze.price_bins_by_breed(stats["all_prices"]),
        "price_trend": stats["price_trend"].to_dict("records"),
        # 图表路径写盘前折成相对项目根：result.json 会随交付包发给别人，
        # 绝对路径到那台机器上指不到任何东西。上面日志里打印的仍是绝对路径。
        "charts": {k: chart_export.portable(v) if v else v
                   for k, v in charts.items()},
    }
    out = config.OUTPUT_DIR / "result.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    log.info("===== 地域差异结论 =====")
    # by_prov 现在按 (品类, 省份) 分组：两个品类混着比"最高/最低"会把土豆的
    # 1 元/公斤和苹果的 10 元/公斤算成同一张榜单，价差倍数毫无意义。
    # 所以逐个品类各报一次。
    if not stats["by_prov"].empty and "品类" in stats["by_prov"].columns:
        for cat, g in stats["by_prov"].groupby("品类"):
            top, bottom = g.iloc[0], g.iloc[-1]
            log.info("[%s] 最高：%s 均价 %s 元/公斤（%s 条）；最低：%s 均价 %s 元/公斤（%s 条）",
                     cat, top["省份"], top["均价"], top["条数"],
                     bottom["省份"], bottom["均价"], bottom["条数"])
            if bottom["均价"]:
                log.info("[%s] 价差倍数：%s 倍", cat,
                         round(top["均价"] / bottom["均价"], 2))
    if offline:
        log.info("库里累计 %d 行（离线重放，未联网、未新增）", total_rows)
    else:
        log.info("库里累计 %d 行；本次组合 %d 个，其中 %d 个有数据",
                 total_rows, len(combo_report), result["combo_summary"]["combos_with_data"])
    log.info("结果已写 %s", out)
    return result


def _parse_args(argv=None):
    ap = argparse.ArgumentParser(description="课题二 惠农网农产品行情采集（苹果 / 土豆）")
    ap.add_argument("--categories", help="逗号分隔的品类名，默认全部（苹果,土豆）")
    ap.add_argument("--provinces", help="逗号分隔的省份名，默认全国+主产区")
    ap.add_argument("--breeds", help="逗号分隔的品种名（仅单品类时生效），默认该品类全部品种")
    ap.add_argument("--pages", type=int, default=config.MAX_PAGES, help="每组合最多页数")
    ap.add_argument("--budget", type=int, default=config.REQUEST_BUDGET, help="每轮请求预算")
    ap.add_argument("--cooldown", type=int, default=config.RATE_LIMIT_BACKOFF,
                    help="预算用尽后的冷却秒数")
    ap.add_argument("--dry-run", action="store_true", help="只打印组合清单，不联网")
    ap.add_argument("--offline", action="store_true",
                    help="不联网，从 market_quote 读回已采集数据重出图")
    return ap.parse_args(argv)


if __name__ == "__main__":
    args = _parse_args()

    if args.offline:
        run_once(offline=True)
        sys.exit(0)

    cats = args.categories.split(",") if args.categories else None
    provs = args.provinces.split(",") if args.provinces else None
    breeds = args.breeds.split(",") if args.breeds else None
    combos = expand_combos(categories=cats, provinces=provs, breeds=breeds)

    if args.dry_run:
        log.info("共 %d 个组合：", len(combos))
        for c in combos:
            log.info("  %s/%s/%s  cdlist-%s-%s-%s-0-0-1/", c["category"], c["breed"], c["prov"],
                     config.CATEGORIES[c["category"]], c["breed_id"], c["prov_id"])
    else:
        run_once(combos, max_pages=args.pages, budget=args.budget,
                 cooldown=args.cooldown)

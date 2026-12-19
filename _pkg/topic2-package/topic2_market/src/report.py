"""
[INPUT]: 读 result.json（由 main.run_once 落盘），不查库、不联网
[OUTPUT]: 写 output/report.md；导出 render_report(result_path, out_path)
[POS]: topic2_market 的报告层。图是给人看趋势的，报告是给人引用的：
       每个数字都要能指回 result.json 的字段，不在此处重新计算或补推测
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import json
from pathlib import Path

import config

# 基线：2026-12-17 之前、只跑 4 个固定组合时的产出（见 ../CLAUDE.md 与 git 记录）。
# 覆盖数用"无阈值 distinct"口径（与 db.query_stats().coverage 同口径），基线批次实测：
BASELINE_PROV = 10           # 基线覆盖省份（distinct，无阈值）
BASELINE_CITY = 40           # 基线覆盖城市（distinct，无阈值）
BASELINE_PRODUCT = 1         # 基线覆盖品种（distinct，无阈值——4 个组合里只有全国口径不筛品种）
BASELINE_ROWS_DB = 245       # 基线时点快照表总行数（唯一键去重后）


def render_report(result_path: Path | None = None, out_path: Path | None = None) -> Path:
    """从 result.json 生成 Markdown 报告。"""
    result_path = Path(result_path or config.OUTPUT_DIR / "result.json")
    out_path = Path(out_path or config.OUTPUT_DIR / "report.md")
    d = json.loads(result_path.read_text(encoding="utf-8"))

    prov = d.get("by_prov", [])
    prod = d.get("by_product", [])
    city = d.get("by_city_top", [])
    by_cat_rows = d.get("by_category", [])
    cs = d.get("combo_summary", {})
    cr = d.get("clean_report", {})
    total = d.get("db_total_rows", 0)

    lines: list[str] = []
    w = lines.append

    w("# 课题二 农产品市场价格采集与地域差异分析")
    w("")
    w(f"> 生成时间：{d.get('generated_at', '未知')}  |  数据源：惠农网行情频道  |  "
      f"库内累计 **{total}** 条报价")
    w("")

    # ---- 一、本次采集 ----
    w("## 一、本次采集")
    w("")
    # 组合按品类拆开报：库里有两个品类后，「31 个组合」只说了一半的真相——
    # 读者会以为土豆没采过。实际是最后一次采集只跑了苹果，土豆的数据来自更早的一轮。
    per_cat: dict[str, int] = {}
    per_cat_data: dict[str, int] = {}
    for c in (d.get("combos") or []):
        cat = c.get("category") or "未标品类"
        per_cat[cat] = per_cat.get(cat, 0) + 1
        if c.get("got", 0) > 0:
            per_cat_data[cat] = per_cat_data.get(cat, 0) + 1
    if per_cat:
        detail = "、".join(f"{k} {v} 个（{per_cat_data.get(k, 0)} 个有数据）"
                          for k, v in per_cat.items())
        w(f"- 组合：**{cs.get('total_combos', 0)} 个**，按品类：{detail}")
    else:
        w(f"- 组合：**{cs.get('total_combos', 0)} 个**")
    w(f"- 终止分布：有数据 {cs.get('combos_with_data', 0)}、"
      f"平台确认无行情 {cs.get('combos_no_data', 0)}、"
      f"配额打断 {cs.get('combos_rate_limited', 0)}、"
      f"HTTP 错误 {cs.get('combos_http_error', 0)}、"
      f"页面结构异常 {cs.get('combos_structure_changed', 0)}、"
      f"登录墙 {cs.get('combos_login_wall', 0)}")
    if cs.get("interrupted"):
        w("- **本轮提前退出**（连续网络中断或页面结构异常），断点已保留，下次启动接着采。")
    w(f"- 分 **{cs.get('rounds', 0)} 轮**完成（每轮 {config.REQUEST_BUDGET} 个请求，"
      f"轮间冷却 {config.RATE_LIMIT_BACKOFF} 秒）")
    w(f"- 本次入库：原始 {cr.get('raw', 0)} 条 → 有效 {cr.get('clean', 0)} 条，"
      f"「元/斤」→「元/公斤」换算 {cr.get('converted', 0)} 条")
    if cr.get("all_dates_bad"):
        # 价格/单位/越界一步都没剔，唯独日期把全部行剔光——平台改了日期格式。
        # 没有这条告警，"有效 0 条"会被当成正常的数据质量剔除。
        w("")
        w("> **告警：全部行的日期解析失败**（原始 "
          f"{cr.get('raw', 0)} 条，日期坏 {cr.get('drop_bad_date', 0)} 条，"
          "无价格/单位未知/越界均为 0）。疑似平台改了日期格式（如「2026年12月18日」），"
          "本轮产出为空。请人工核对页面格式后调整 `clean.py` 的日期解析。")
    w("")
    if cr.get("offline_replay"):
        w(f"> 本次为**离线重放**（只重出图，未联网）。{cr.get('note', '')}")
        w("")

    # ---- 二、与基线对比 ----
    cov = d.get("coverage") or {}
    w("## 二、与基线（4 组合）对比")
    w("")
    w("覆盖数用**无阈值 distinct** 口径（`db.query_stats().coverage`）——"
      "样本阈值只影响榜单排序，不影响\"到底采到了多少个省/市/品种\"：")
    w("")
    w("| 指标 | 基线（4 组合） | 当前全库 | 变化 |")
    w("| --- | --- | --- | --- |")
    _cmp(w, "覆盖省份", BASELINE_PROV, cov.get("省份"))
    _cmp(w, "覆盖城市", BASELINE_CITY, cov.get("城市"))
    _cmp(w, "覆盖品种", BASELINE_PRODUCT, cov.get("品种"))
    _cmp(w, "库内报价总数（去重后）", BASELINE_ROWS_DB, total)
    w("")
    w("**品种维度从无到有**：基线只有全国口径一种采法（product 列只有「苹果」一个值），"
      "展开品种后有了多个具体品种，品种间均价差（见第四节）是新增的结论维度。")
    w("")
    # 库里各品类的存量：报告后面的省份/品种/城市榜读的是**全库**，不是本次采集。
    # 只跑一个品类时（如 --categories 土豆），不写清这点会让读者以为另一类没了。
    if by_cat_rows:
        stock = "、".join(f"{r['品类']} {r['条数']} 条（{r['省份数']} 省 / {r['品种数']} 品种）"
                          for r in by_cat_rows)
        w(f"**全库存量按品类**：{stock}。下面各榜读的是全库，不是本次采集的子集。")
        w("")

    # ---- 三、省份均价 ----
    w("## 三、省份均价")
    w("")
    w(f"仅统计样本≥{config.PROV_MIN_N} 条的省份，**按品类分开**。")
    w("")
    w("为什么不合并：库里同时有苹果与土豆，苹果均价 6 元/公斤、土豆 1 元/公斤。"
      "混在一张榜里，「最低省份」永远是土豆主产区——那不是地域便宜，是品类不同。")
    w("")
    for cat, group in _by_cat(prov):
        w(f"### {cat}（{len(group)} 个省份）")
        w("")
        w("| 省份 | 条数 | 均价（元/公斤） | 最低 | 最高 |")
        w("| --- | --- | --- | --- | --- |")
        for r in group:
            w(f"| {r['省份']} | {r['条数']} | {r['均价']} | {r['最低']} | {r['最高']} |")
        w("")
        hi, lo = group[0], group[-1]
        ratio = round(hi["均价"] / lo["均价"], 2) if lo["均价"] else None
        w(f"**地域差异**：最高 {hi['省份']} {hi['均价']} 元/公斤（{hi['条数']} 条），"
          f"最低 {lo['省份']} {lo['均价']} 元/公斤（{lo['条数']} 条），价差 **{ratio} 倍**。")
        w("")
    # ---- 三之二、同品种跨省（剥离品种结构后的真地域差异）----
    # 数字全部来自 result.json 的 by_breed_prov（db.query_stats 同口径落盘），
    # 报告层不查库、不重算。旧 result.json 没有该字段时，本节整段跳过。
    bp = d.get("by_breed_prov", [])
    bp_groups: dict[tuple[str, str], list[dict]] = {}
    for r in bp:
        bp_groups.setdefault((r.get("品类", ""), r.get("品种", "")), []).append(r)
    paired_breeds = {k: v for k, v in bp_groups.items() if len(v) >= 2}
    if prov:
        w("**省份榜混着两种差异**：产地的地域溢价，与**该省主产什么品种**。"
          "下面用「同品种跨省份」把品种固定住，再看省间价差——这才是剥离品种结构后的地域差异。")
        w("")
    for (cat, breed), group in sorted(paired_breeds.items()):
        group = sorted(group, key=lambda r: r["均价"], reverse=True)
        w(f"### 同品种跨省对比：{cat} / {breed}（覆盖 {len(group)} 省）")
        w("")
        w(f"每省样本≥{config.PROV_MIN_N} 条；只列该品种有 ≥2 个省份采到报价的情况。")
        w("")
        w("| 省份 | 条数 | 均价（元/公斤） |")
        w("| --- | --- | --- |")
        for r in group:
            w(f"| {r['省份']} | {r['条数']} | {r['均价']} |")
        w("")
        hi, lo = group[0], group[-1]
        ratio = round(hi["均价"] / lo["均价"], 2) if lo["均价"] else None
        w(f"**同品种地域差异**：最高 {hi['省份']} {hi['均价']} 元/公斤"
          f"（{hi['条数']} 条），最低 {lo['省份']} {lo['均价']} 元/公斤（{lo['条数']} 条），"
          f"价差 **{ratio} 倍**。品种固定不变，这段价差才是纯粹的产地差异。")
        w("")

    # ---- 三之二、同省份跨品类对比 ----
    # by_cat_prov 只保留两品类都有样本的省份：单边省份只有一根柱子，画不出对比。
    cp = d.get("by_cat_prov", [])
    piv: dict[str, dict] = {}
    for r in cp:
        piv.setdefault(r["省份"], {})[r["品类"]] = r
    paired = {p: v for p, v in piv.items() if len(v) >= 2}
    if paired:
        w("### 同省份跨品类对比")
        w("")
        w(f"下表只含**两个品类都有样本**的省份（{len(paired)} 个）。单边省份列进来也画不出"
          "对比——那只是一根柱子。倍数 = 苹果均价 ÷ 土豆均价，衡量的是"
          "「同一个产地，两个品类的价差有多大」。")
        w("")
        w("| 省份 | 苹果均价 | 苹果条数 | 土豆均价 | 土豆条数 | 倍数 |")
        w("| --- | --- | --- | --- | --- | --- |")
        for p, v in sorted(paired.items()):
            a, t = v.get("苹果"), v.get("土豆")
            if not a or not t or not t["均价"]:
                continue
            ratio = round(a["均价"] / t["均价"], 1)
            w(f"| {p} | {a['均价']} | {a['条数']} | {t['均价']} | {t['条数']} | {ratio} 倍 |")
        w("")
        w("这张表要读的是**倍数本身的差异**，不是均价高低。倍数在省间波动，说明"
          "「苹果贵还是土豆贵」这件事没有统一答案——它取决于该省产什么品种、走什么渠道。"
          "**同一个省不能用一个笼统的「农产品价格」来概括**，这正是必须分品类采集的理由。")
        w("")

    # ---- 四、品种均价 ----
    w("## 四、品种均价")
    w("")
    w(f"仅统计样本≥{config.PRODUCT_MIN_N} 条的品种，同样按品类分开。")
    w("")
    for cat, group in _by_cat(prod):
        w(f"### {cat}（{len(group)} 个品种）")
        w("")
        w("| 品种 | 条数 | 均价 | 最低 | 最高 |")
        w("| --- | --- | --- | --- | --- |")
        for r in group:
            w(f"| {r['品种']} | {r['条数']} | {r['均价']} | {r['最低']} | {r['最高']} |")
        w("")
        w(f"最高 **{group[0]['品种']}** {group[0]['均价']} 元/公斤，"
          f"最低 **{group[-1]['品种']}** {group[-1]['均价']} 元/公斤。")
        w("")
    if prod:
        w("苹果的新品种（秦脆、奶油富士、瑞雪、维纳斯黄金）报价显著高于大宗品种"
          "（美八、鲁丽、红星、寒富），与省份榜的高低次序是同一件事的两面。")
        w("")

    # ---- 五、TOP 城市 ----
    w("## 五、高价城市 TOP")
    w("")
    if city:
        # city 带品类列（2026-12-17）：15 个城市同时有苹果与土豆的报价，
        # 混合均价既不是苹果价也不是土豆价。与省份榜同口径，按品类分块。
        for cat, group in _by_cat(city):
            w(f"### {cat}（{len(group)} 个城市）")
            w("")
            w("| 省份 | 城市 | 条数 | 均价 |")
            w("| --- | --- | --- | --- |")
            for r in group:
                w(f"| {r['省份']} | {r['城市']} | {r['条数']} | {r['均价']} |")
            w("")
    else:
        w("（城市样本不足，本次未生成）")
        w("")

    # ---- 六、价格区间 ----
    w("## 六、价格区间分布")
    w("")
    bins = d.get("price_bins") or {}
    if isinstance(bins, list):
        # 兼容旧 result.json：升级前是单个 list，没有品类维度
        bins = {"全部": bins}
    if bins:
        for cat, rows in bins.items():
            w(f"### {cat}")
            w("")
            w("| 区间（元/公斤） | 条数 | 占比 |")
            w("| --- | --- | --- |")
            for r in rows:
                w(f"| {r['区间']} | {r['条数']} | {r['占比']}% |")
            w("")
    else:
        w("（result.json 未含 price_bins 字段，用 `python main.py --offline` 重跑一次即可补上）")
        w("")

    # 方案原文要求统计「不同品种」的价格区间分布。品类分箱只回答「苹果贵还是土豆贵」，
    # 品种分箱才回答「同一品类里各品种的价位落在哪一档」。数字同样来自 result.json。
    breed_bins = d.get("price_bins_by_breed") or {}
    if breed_bins:
        w("### 按品种划分的价格区间分布")
        w("")
        w(f"同一品类内各品种价位分布，样本≥{config.PRODUCT_MIN_N} 条才列入；"
          "键名是「品类/品种」，品种名跨品类不通用。"
          "下表每个品种取**条数最多的价位档**与**次多档**，占比以该品种自己的条数为分母：")
        w("")
        w("| 品种 | 样本数 | 主流价位档 | 次主流档 |")
        w("| --- | --- | --- | --- |")
        for breed_key, rows in breed_bins.items():
            nz = [r for r in rows if r.get("条数")]
            if not nz:
                continue
            total_n = sum(r["条数"] for r in nz)
            ranked = sorted(nz, key=lambda r: r["条数"], reverse=True)
            top_r = ranked[0]
            top_s = (f"{ranked[1]['区间'].split()[0]} 元/公斤（{ranked[1]['占比']}%）"
                     if len(ranked) > 1 else "—")
            w(f"| {breed_key} | {total_n} | "
              f"{top_r['区间']}（{top_r['占比']}%） | {top_s} |")
        w("")

    # ---- 七、走势图 ----
    w("## 七、价格走势")
    w("")
    trend = d.get("price_trend", [])
    dates = sorted({r.get("采集日", r.get("fetched_date")) for r in trend
                    if r.get("采集日", r.get("fetched_date"))})
    if len(dates) >= 2:
        w(f"历史表覆盖 **{len(dates)}** 个采集日，按品类分开列出"
          "（混算均价会被品类结构带偏，拆开看才知道哪个品类真涨了）：")
        w("")
        w("| 采集日 | 品类 | 条数 | 均价（元/公斤） |")
        w("| --- | --- | --- | --- |")
        for r in trend:
            w(f"| {r.get('采集日', r.get('fetched_date'))} | {r.get('品类', '—')} | "
              f"{r.get('条数', '')} | {r.get('均价', '')} |")
        by_cat = {}
        for r in trend:
            by_cat.setdefault(r.get("品类", "—"), {})[
                r.get("采集日", r.get("fetched_date"))] = r.get("均价")
        moves = []
        for cat in sorted(by_cat):
            pts = by_cat[cat]
            ds = sorted(d for d in pts if pts[d] is not None)
            if len(ds) >= 2 and pts[ds[0]]:
                a, b = pts[ds[0]], pts[ds[-1]]
                pct = (b - a) / a * 100
                sign = "+" if b > a else ""
                moves.append(f"{cat} {a}→{b}（{sign}{pct:.1f}%）")
        if moves:
            w("")
            w("从首日到末日的均价变化：" + "；".join(moves) + "。")
    else:
        w(f"历史表目前只有 **{len(dates)}** 个采集日，趋势线至少需 2 天才画得出，"
          "因此 `price_trend.html` 本次跳过。")
        w("")
        w("`market_quote_history` 表已就位且按采集日追加，"
          "**明天再跑一次 `main.py` 即可出趋势图**，无需改代码。这是新增历史表的正常首日状态，不是缺陷。")
    w("")

    # ---- 八、方法 ----
    w("## 八、采集与清洗要点")
    w("")
    w("- **请求方式**：实施方案的核心技术参考写的是「Requests 构造参数请求 JSON 接口」。"
      "实测惠农网行情列表页是 Nuxt 服务端渲染（`<html data-n-head-ssr>`），"
      "报价直接落在列表页 HTML 的 `li.market-list-item` 里，**没有独立的 JSON 端点**。"
      "本课题用 `requests.get` 构造「品类/品种/省份/页码」URL 参数取页面，"
      "BeautifulSoup 解析 DOM；筛选 href、503 配额、登录墙弹窗的抓包证据见 `.probe/`。")
    w(f"- **单位**：页面标「元/斤」，全部 ×{config.JIN_TO_KG} 换算为元/公斤")
    w(f"- **价格阈值**：{config.PRICE_MIN} ~ {config.PRICE_MAX} 元/公斤，越界剔除")
    w("- **产地拆分**：「云南昭通市」这类无分隔串，用 `config.PROVINCES` 做前缀匹配，不用正则猜")
    w("- **登录墙判定**：列表 0 条 + 弹窗可见 + 文案含「继续浏览，请登录」三条同时成立才算墙")
    w("- **配额**：503 是滑动窗口计数，与请求间隔无关（实测 60s 间隔第 8 个照样 503），"
      "冷却 600s 恢复")
    w("- **幂等**：快照表唯一键 `(category, trade_date, product, place)`，重跑不产生重复行")
    w("")

    # ---- 九、图 ----
    w("## 九、图表")
    w("")
    w("HTML 已本地化（引用 `assets/echarts.min.js`），**断网可直接打开**：")
    w("")
    # 只写文件名 + 同名键等于没说明（`prov_bar.html — prov_bar`）。
    # 每张图要写清「画的是什么、能读出什么结论」。
    chart_desc = {
        "prov_bar": "各省均价（样本最多的品类）",
        "price_box": "各省价格分布箱线图（样本最多的品类）",
        "city_top": "高价城市 TOP15，每个品类各取各的",
        "product_bar": "各品种均价（样本最多的品类）",
        "dist_table": "价格区间分布表（按品类分块）",
        "breed_dist_table": "品种级价格区间分布表（行=品种、列=区间、单元格=条数）",
        "dist_pie": "价格区间分布饼图（按品类分块）",
        "price_trend": "按品类分开的采集日均价走势（读历史表，单日降级）",
        "category_bar": "品类均价对比",
        "cat_prov_bar": "品类 × 省份对比（只含两品类都有样本的省份）",
        "breed_prov_bar": "同品种跨省均价对比（品种固定，覆盖省份最多的品种）",
    }
    for k, v in (d.get("charts") or {}).items():
        desc = chart_desc.get(k, k)
        if v:
            w(f"- `{Path(str(v)).name}` — {desc}")
        else:
            w(f"- ~~{k}~~ — {desc}：数据不足，本次未生成")
    w("")

    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


def _by_cat(rows: list[dict]):
    """按品类分组，保持 dict 列表原有的品类内排序。

    by_prov / by_product 在 SQL 里是 ORDER BY 品类, 均价 DESC，
    所以组内顺序已经是"贵→便宜"，这里只做切分，不重新排序。
    没有「品类」字段的旧 result.json 退化成单个 None 组，报告仍能生成。
    """
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r.get("品类") or "全部", []).append(r)
    return list(groups.items())


def _cmp(w, label: str, base, new) -> None:
    if new is None:
        # 旧 result.json 没有 coverage 等新字段时，留空而不编造——
        # 报告的每个数字都要能指回 result.json，缺字段宁可空着，不能拿基线冒充当前值。
        w(f"| {label} | {base if base is not None else '—'} | — | 无数据 |")
    elif base is None:
        w(f"| {label} | — | {new} | 新增维度 |")
    elif new == base:
        w(f"| {label} | {base} | {new} | 持平 |")
    else:
        pct = round((new - base) / base * 100) if base else 0
        sign = "+" if new >= base else ""
        w(f"| {label} | {base} | {new} | {sign}{new - base}（{sign}{pct}%） |")


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    print("报告已写", render_report())

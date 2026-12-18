"""
[INPUT]: 依赖 pyecharts 的 Bar/Boxplot/Pie/Line；依赖 pandas 聚合结果；依赖 common/chart_export 做离线化
[OUTPUT]: 导出 render_prov_bar / render_price_box / render_city_top / render_product_bar /
          render_dist_table / render_breed_dist_table（品种级区间矩阵表）/ render_dist_pie /
          render_price_trend / render_category_bar / render_cat_prov_bar /
          render_breed_prov_bar 与 price_bins / price_bins_by_category /
          price_bins_by_breed，均写 HTML 到 output/
[POS]: topic2_market 的可视化层。只读聚合表，不碰网络与数据库；
       走势图读历史表并按品类分开画线（混算均价会被品类结构带偏），
       只有 1 个采集日时降级返回空串
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import sys
from pathlib import Path

from pyecharts import options as opts
from pyecharts.charts import Bar, Boxplot, Line, Pie

import config

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))
from chart_export import render_offline      # noqa: E402


def _write(chart, name: str) -> str:
    return render_offline(chart, config.OUTPUT_DIR, name)


def _dominant_category(df):
    """挑样本最多的品类，返回 (品类名, 该品类的子表)。

    为什么省份/品种两张图只画一个品类：苹果均价 3~10 元/公斤、土豆 1 元/公斤，
    混在同一根 y 轴上，土豆那几根柱子会被压成贴地的线，等于看不见。
    跨品类对比由 category_bar（均价柱）与 cat_prov_bar（同省对比）负责，
    这两张图的 y 轴各自独立，量级差不会互相破坏。

    两种输入都要支持：
      - 聚合表（by_prov/by_product）：有「条数」列，按条数求和选品类；
      - 明细表（all_prices）：没有「条数」列，按行数选品类。
    """
    if "品类" not in df.columns:
        return None, df
    if "条数" in df.columns:
        counts = df.groupby("品类")["条数"].sum()
    else:
        counts = df.groupby("品类").size()
    counts = counts.sort_values(ascending=False)
    if counts.empty:
        return None, df
    cat = counts.index[0]
    return cat, df[df["品类"] == cat]


def render_prov_bar(df) -> str:
    """各省均价横向对比。地域差异是课题的核心结论，因此单独一张。

    2026-12-17 起库里有两个品类，本图只画样本最多的那个（通常是苹果），
    副标题写明是哪个品类，避免读图的人以为这是"全部农产品"的均价。
    """
    if df.empty:
        return ""
    cat, sub = _dominant_category(df)
    if sub.empty:
        return ""
    data = sub.sort_values("均价")
    scope = f"{cat}，" if cat else ""
    bar = (
        Bar(init_opts=opts.InitOpts(width="1000px", height="460px"))
        .add_xaxis(data["省份"].tolist())
        .add_yaxis("均价（元/公斤）", data["均价"].tolist())
        .add_yaxis("最低价", data["最低"].tolist(), stack=None)
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title=f"各省份{cat or ''}均价对比",
                subtitle=f"{scope}单位统一换算为 元/公斤；仅统计条数≥{config.PROV_MIN_N} 的省份"),
            yaxis_opts=opts.AxisOpts(name="元/公斤"),
            xaxis_opts=opts.AxisOpts(name="省份", axislabel_opts=opts.LabelOpts(rotate=45)),
            tooltip_opts=opts.TooltipOpts(trigger="axis"),
            legend_opts=opts.LegendOpts(pos_top="6%"))
    )
    return _write(bar, "prov_bar.html")


def render_price_box(all_prices, min_n: int = 3) -> str:
    """各省价格箱线图，一眼看出中位价、四分位区间与离群点。

    横轴必须是省份而不是「全部报价」：单箱只能回答「整体什么价」，
    回答不了课题二要的「哪个省贵」。按省份分组后，箱体的相对高低就是地域差异本身。
    样本数少于 min_n 的省份不出箱——一条报价也能画出「箱体」，那是假象。

    2026-12-17 起只画样本最多的品类（`_dominant_category`）：把土豆的报价
    并进同一个省的箱体，箱体被拉长、中位数被拽低，地域差异就看不清了。
    """
    if all_prices.empty or "prov_short" not in all_prices.columns:
        return ""
    cat, sub = _dominant_category(all_prices)

    def q(s, p):
        k = (len(s) - 1) * p
        lo, hi = int(k), min(int(k) + 1, len(s) - 1)
        return s[lo] + (s[hi] - s[lo]) * (k - lo)

    groups = []
    for prov, g in sub.dropna(subset=["price_kg", "prov_short"]).groupby("prov_short"):
        vals = sorted(g["price_kg"].tolist())
        if prov == "" or len(vals) < min_n:
            continue
        groups.append({
            "prov": prov, "n": len(vals),
            "box": [round(q(vals, p), 2) for p in (0.0, 0.25, 0.5, 0.75, 1.0)],
        })
    if not groups:
        return ""
    # 按中位数降序：横轴顺序与省份均价柱状图一致，两张图能对着看
    groups.sort(key=lambda d: d["box"][2], reverse=True)

    box = (
        Boxplot(init_opts=opts.InitOpts(width="1000px", height="460px"))
        .add_xaxis([g["prov"] for g in groups])
        .add_yaxis("价格分布", [g["box"] for g in groups],
                   tooltip_opts=opts.TooltipOpts(is_show=True))
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title=f"各省{cat or ''}价格分布箱线图",
                subtitle=f"{cat + '；' if cat else ''}仅统计条数≥{min_n} 的省份；"
                         f"箱体为四分位区间，中线为中位数"),
            yaxis_opts=opts.AxisOpts(name="元/公斤"),
            xaxis_opts=opts.AxisOpts(name="省份"),
            tooltip_opts=opts.TooltipOpts(trigger="item"))
    )
    return _write(box, "price_box.html")


def render_city_top(df, top: int = 15) -> str:
    """均价最高的城市 TOP N，用于找出"高价产地"。

    2026-12-17 起 df 带「品类」列：15 个城市同时有苹果与土豆的报价，
    混合均价既不是苹果价也不是土豆价。这里只画样本最多的品类，
    与 prov_bar / price_box / product_bar 同一口径，副标题写明是哪个品类。
    """
    if df.empty:
        return ""
    cat, sub = _dominant_category(df)
    if sub.empty:
        return ""
    data = sub.head(top)
    labels = [f"{r['省份'] or ''}{r['城市'] or ''}" for _, r in data.iterrows()]
    scope = f"{cat}；" if cat else ""
    bar = (
        Bar(init_opts=opts.InitOpts(width="1000px", height="440px"))
        .add_xaxis(labels)
        .add_yaxis("均价（元/公斤）", data["均价"].tolist())
        .set_global_opts(
            title_opts=opts.TitleOpts(title=f"均价最高的 {top} 个城市",
                                      subtitle=f"{scope}仅统计条数≥2 的城市"),
            yaxis_opts=opts.AxisOpts(name="元/公斤"),
            xaxis_opts=opts.AxisOpts(axislabel_opts=opts.LabelOpts(rotate=40)),
            tooltip_opts=opts.TooltipOpts(trigger="axis"))
    )
    return _write(bar, "city_top.html")


def render_product_bar(df, min_n: int | None = None) -> str:
    """各品种均价横向对比。

    为什么需要它：省份图回答"哪里贵"，回答不了"哪个品种贵"。
    样本从 4 个固定组合扩到「品种 × 省份」后，品种维度才有统计意义——
    以前单个品种只有零星几条，画出来是噪声。

    min_n 过滤：品种比省份碎得多，31 个品种里大量只有 1~4 条。
    一条报价的"均价"就是那条报价本身，放进排名会霸榜（高价品种恰好只采到一条）。
    缺省用 config.PRODUCT_MIN_N（当前 5），与 db 层 HAVING 阈值同源。
    """
    if df.empty:
        return ""
    cat, sub = _dominant_category(df)
    floor = config.PRODUCT_MIN_N if min_n is None else min_n
    data = sub[sub["条数"] >= floor].sort_values("均价")
    if data.empty:
        return ""
    scope = f"{cat}；" if cat else ""
    bar = (
        Bar(init_opts=opts.InitOpts(width="1000px", height="520px"))
        .add_xaxis(data["品种"].tolist())
        .add_yaxis("均价（元/公斤）", data["均价"].tolist())
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title=f"各品种{cat or ''}均价对比",
                subtitle=f"{scope}单位元/公斤；仅统计条数≥{floor} 的品种"),
            yaxis_opts=opts.AxisOpts(name="元/公斤"),
            xaxis_opts=opts.AxisOpts(name="品种", axislabel_opts=opts.LabelOpts(rotate=45)),
            tooltip_opts=opts.TooltipOpts(trigger="axis"))
    )
    return _write(bar, "product_bar.html")


# ---- 价格区间切分 ----
# 方案要求「价格区间分布表」，饼图只是它的可视化。两者必须用同一套分箱，
# 否则表格和图上对不上号。因此把 bins/labels 与统计逻辑抽出来共用。
_PRICE_BINS = [0, 2, 4, 6, 8, 10, 15, 20, 30, 50, 500]
_PRICE_LABELS = ["0-2", "2-4", "4-6", "6-8", "8-10", "10-15",
                 "15-20", "20-30", "30-50", "50+"]


def price_bins(all_prices, category: str | None = None) -> list[dict]:
    """按固定区间统计条数与占比。返回 [{区间, 条数, 占比}]，空区间也保留（表要完整）。

    category 指定时只统计该品类。2026-12-17 起库里有两个品类，
    混算会让「0-2 元/公斤」那档被土豆占满——那档说的是土豆，不是苹果。
    """
    df = all_prices
    if category is not None and "品类" in all_prices.columns:
        df = all_prices[all_prices["品类"] == category]
    vals = df["price_kg"].dropna().tolist()
    total = len(vals)
    counts = [0] * len(_PRICE_LABELS)
    for v in vals:
        for i in range(len(_PRICE_BINS) - 1):
            if _PRICE_BINS[i] <= v < _PRICE_BINS[i + 1]:
                counts[i] += 1
                break
    return [{"区间": f"{_PRICE_LABELS[i]} 元/公斤",
             "条数": c,
             "占比": round(c / total * 100, 1) if total else 0.0}
            for i, c in enumerate(counts)]


def price_bins_by_category(all_prices) -> dict[str, list[dict]]:
    """按品类分别切箱。没有「品类」列时退化成 {"全部": [...]}，调用方无需分支。"""
    if "品类" not in all_prices.columns:
        return {"全部": price_bins(all_prices)}
    out: dict[str, list[dict]] = {}
    for cat in all_prices["品类"].dropna().unique():
        bins = price_bins(all_prices, cat)
        if sum(r["条数"] for r in bins):
            out[str(cat)] = bins
    return out


def price_bins_by_breed(all_prices, min_n: int | None = None) -> dict[str, list[dict]]:
    """按品种分别切箱。方案要求统计「不同品种」的价格区间分布。

    按品类切箱只回答了「苹果贵还是土豆便宜」，那是品类之间的量级差。
    品种级切箱才回答「同一品类里红富士和秦脆的价位分布差在哪一档」，
    这正是官方要求的那张表的落点。

    只保留样本数达标的品种（默认 config.PRODUCT_MIN_N）：一条报价的"分布"是假的。
    品种名跨品类不通用（黄心土豆与黄元帅不在同一层级），所以键是「品类/品种」。
    product = category 的行不是品种，是没标品种的混合报价，跳过。
    """
    if "品类" not in all_prices.columns or "品种" not in all_prices.columns:
        return {}
    floor = config.PRODUCT_MIN_N if min_n is None else min_n
    out: dict[str, list[dict]] = {}
    for (cat, breed), g in all_prices.groupby(["品类", "品种"], dropna=True):
        if cat == breed:                      # 没标品种的混合报价，不是品种
            continue
        bins = price_bins(g, None)
        total = sum(r["条数"] for r in bins)
        if total < floor:
            continue
        out[f"{cat}/{breed}"] = bins
    return out


def render_breed_prov_bar(by_breed_prov, min_provs: int = 2) -> str:
    """同品种跨省均价对比——剥离品种结构后真正的地域差异。

    by_prov 按品类分省，仍混着品种：一个省均价高，可能是因为它主产秦脆，
    不是产地溢价。这张图把品种固定住，各省放在同一根 y 轴上比，
    才回答得出官方要的「各省份同品种均价」。

    只画覆盖省份最多的那个品种：一张图一套 y 轴，两个品种的量级差会把矮的一组压扁。
    """
    if by_breed_prov is None or by_breed_prov.empty:
        return ""
    if "品种" not in by_breed_prov.columns:
        return ""
    span = by_breed_prov.groupby(["品类", "品种"])["省份"].nunique().sort_values(ascending=False)
    if span.empty:
        return ""
    cat, breed = span.index[0]
    sub = by_breed_prov[(by_breed_prov["品类"] == cat) & (by_breed_prov["品种"] == breed)]
    if len(sub) < min_provs:
        return ""
    data = sub.sort_values("均价")
    bar = (
        Bar(init_opts=opts.InitOpts(width="1000px", height="460px"))
        .add_xaxis(data["省份"].tolist())
        .add_yaxis("均价（元/公斤）", data["均价"].tolist())
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title=f"同品种跨省均价对比（{breed}）",
                subtitle=f"品种固定不变，只比产地；每省样本≥{config.PROV_MIN_N} 条；"
                         f"覆盖 {len(data)} 个省份"),
            yaxis_opts=opts.AxisOpts(name="元/公斤"),
            xaxis_opts=opts.AxisOpts(name="省份", axislabel_opts=opts.LabelOpts(rotate=45)),
            tooltip_opts=opts.TooltipOpts(trigger="axis"))
    )
    return _write(bar, "breed_prov_bar.html")


def render_dist_table(all_prices) -> str:
    """价格区间分布表（方案原文要求的是「表」，不是饼图）。

    用 HTML 表格而不是 pyecharts：表格要能被复制进报告、能直接读数字，
    图表做不到这两件事。样式内联，离线双击即可打开。

    2026-12-17 起按品类分块：两个品类合一张表时，「0-2 元/公斤」那档
    91 条几乎全是土豆，读者会以为苹果也在这个价位。分块后每块自成一体，
    条数与占比的分母都是该品类自己的总数。
    """
    groups = price_bins_by_category(all_prices)
    if not groups:
        return ""

    sections = []
    for cat, rows in groups.items():
        total = sum(r["条数"] for r in rows)
        if total == 0:
            continue
        peak = max(rows, key=lambda r: r["条数"])          # 条数最多的一档
        body = "\n".join(
            "<tr{cls}><td>{区间}</td><td class='num'>{条数}</td>"
            "<td class='num'>{占比}%</td></tr>".format(
                cls=" class='peak'" if r["区间"] == peak["区间"] else "", **r)
            for r in rows)
        sections.append(f"""
<h2>{cat}<span class="count">共 {total} 条</span></h2>
<div class="sub">浅蓝底为条数最多的一档（{peak["区间"]}，占 {peak["占比"]}%）</div>
<table>
  <thead><tr><th>价格区间</th><th style="text-align:right">条数</th>
  <th style="text-align:right">占比</th></tr></thead>
  <tbody>
{body}
  </tbody>
</table>""")

    if not sections:
        return ""

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>价格区间分布表</title>
<style>
  body {{ font-family: system-ui, -apple-system, "PingFang SC", sans-serif;
         margin: 28px; color: #1f2329; background: #fff; }}
  h1 {{ font-size: 20px; margin: 0 0 6px; }}
  h2 {{ font-size: 16px; margin: 26px 0 4px; }}
  .count {{ font-size: 12px; font-weight: 400; color: #646a73; margin-left: 8px; }}
  .sub {{ color: #646a73; font-size: 13px; margin-bottom: 10px; }}
  table {{ border-collapse: collapse; width: 520px; font-size: 14px; }}
  th, td {{ border: 1px solid #dee0e3; padding: 8px 12px; text-align: left; }}
  th {{ background: #f5f6f7; font-weight: 600; }}
  td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  tr.peak td {{ background: #e8f3ff; font-weight: 600; }}
  .note {{ margin-top: 14px; font-size: 12px; color: #646a73; }}
</style></head><body>
<h1>价格区间分布表</h1>
<div class="sub">单位统一为元/公斤；每个品类单独统计，占比的分母是该品类自己的条数</div>
{"".join(sections)}
<div class="note">分箱规则：左闭右开。与「价格区间分布」饼图使用同一套区间，数字可互相对照。</div>
</body></html>"""
    path = config.OUTPUT_DIR / "dist_table.html"
    path.write_text(html, encoding="utf-8")
    # 返回绝对路径，与 _write() 的其余图表保持一致（它们都走 render_offline）。
    # 折成相对路径是写 result.json 那一刻的事，由 main 统一做——
    # 在这里折会让「进程内读文件」和「写进交付 JSON」两件事混在一起。
    return str(path)


def render_breed_dist_table(all_prices) -> str:
    """品种级价格区间分布表（矩阵）：行=品种，列=价格区间，单元格=条数。

    方案原文要求「统计不同品种的价格区间分布」。按品类切箱只回答
    「苹果贵还是土豆便宜」；品种级切箱才能回答「红富士的价位压在哪一档、
    秦脆又压在哪一档」——这正是这张表的落点。

    为什么用矩阵而不是 29 张小表：品种多时一张表比 N 张紧凑得多，
    同一行横读就是「这个品种的主流价位」，同一列竖读是「这一档都有谁」。
    单元格深色表示该品种在该档的条数占比高（≥40%），浅色表示少量。
    只保留样本数达标的品种（config.PRODUCT_MIN_N），一条报价的"分布"是假的。
    product = category 的行不是品种（混合报价），跳过。
    """
    groups = price_bins_by_breed(all_prices)
    if not groups:
        return ""

    labels = [r["区间"] for r in groups[next(iter(groups))]]
    sections = []
    for cat in sorted({k.split("/")[0] for k in groups}):
        rows = [(k, v) for k, v in groups.items() if k.startswith(cat + "/")]
        if not rows:
            continue
        # 组内排序：主流档占比降序，让"谁最集中"一眼可见
        def _peak(items):
            bins = items[1]
            peak = max(bins, key=lambda r: r["条数"])
            return -(peak["条数"] / max(1, sum(r["条数"] for r in bins)))
        rows.sort(key=_peak)

        head = "".join(f"<th>{lbl.replace(' 元/公斤', '')}</th>" for lbl in labels)
        body_rows = []
        for key, bins in rows:
            total = sum(r["条数"] for r in bins)
            tds = []
            for r in bins:
                pct = r["条数"] / total * 100 if total else 0.0
                cls = " class='hot'" if pct >= 40 else (" class='warm'" if pct >= 15 else "")
                tds.append(f"<td{cls}>{r['条数']}</td>")
            body_rows.append(
                f"<tr><th class='breed'>{key.split('/', 1)[1]}"
                f"<span class='n'>{total} 条</span></th>{''.join(tds)}</tr>")
        sections.append(f"""
<h2>{cat}</h2>
<table class="matrix">
  <thead><tr><th class="breed">品种 \\ 区间</th>{head}</tr></thead>
  <tbody>
{chr(10).join(body_rows)}
  </tbody>
</table>""")

    if not sections:
        return ""

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>品种级价格区间分布表</title>
<style>
  body {{ font-family: system-ui, -apple-system, "PingFang SC", sans-serif;
         margin: 28px; color: #1f2329; background: #fff; }}
  h1 {{ font-size: 20px; margin: 0 0 6px; }}
  h2 {{ font-size: 16px; margin: 26px 0 4px; }}
  .sub {{ color: #646a73; font-size: 13px; margin-bottom: 10px; }}
  table.matrix {{ border-collapse: collapse; font-size: 13px; }}
  table.matrix th, table.matrix td {{ border: 1px solid #dee0e3; padding: 6px 10px;
         text-align: center; font-variant-numeric: tabular-nums; }}
  table.matrix thead th {{ background: #f5f6f7; font-weight: 600; white-space: nowrap; }}
  table.matrix tbody th.breed {{ text-align: left; font-weight: 600; white-space: nowrap; }}
  table.matrix tbody th.breed .n {{ font-weight: 400; color: #646a73; font-size: 11px;
         margin-left: 6px; }}
  table.matrix td.hot {{ background: #d3e3fd; font-weight: 600; }}
  table.matrix td.warm {{ background: #eef3fe; }}
  .note {{ margin-top: 14px; font-size: 12px; color: #646a73; }}
</style></head><body>
<h1>品种级价格区间分布表</h1>
<div class="sub">行=品种，列=价格区间（元/公斤），单元格=条数；深蓝=该品种该档占比≥40%，浅蓝≥15%</div>
{"".join(sections)}
<div class="note">分箱规则与品类级分布表（dist_table.html）相同，数字可互相对照。
只列样本≥{config.PRODUCT_MIN_N} 条的品种；品种行内按主流档占比降序。</div>
</body></html>"""
    path = config.OUTPUT_DIR / "breed_dist_table.html"
    path.write_text(html, encoding="utf-8")
    return str(path)


def render_dist_pie(all_prices) -> str:
    """把连续价格切成区间，看市场主流价位落在哪一档。与分布表共用 price_bins。

    多品类时画成饼图会互相盖住（两张饼要并排，pyecharts 一个 Pie 只能一套数据），
    因此每个品类一个扇区组：图例前缀是品类名，鼠标悬浮能看到该品类的条数。
    """
    if all_prices.empty:
        return ""
    groups = price_bins_by_category(all_prices)
    pairs = [(f"{cat} {r['区间']}", r["条数"])
             for cat, rows in groups.items() for r in rows if r["条数"]]
    if not pairs:
        return ""
    pie = (
        Pie(init_opts=opts.InitOpts(width="880px", height="480px"))
        .add("条数", pairs, radius=["28%", "58%"])
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title="价格区间分布",
                subtitle="按品类分开统计；图例前缀为品类名"),
            legend_opts=opts.LegendOpts(orient="vertical", pos_top="10%", pos_left="1%",
                                        item_height=11, textstyle_opts=opts.TextStyleOpts(font_size=11)))
        .set_series_opts(label_opts=opts.LabelOpts(is_show=False))
    )
    return _write(pie, "dist_pie.html")


def render_price_trend(price_trend) -> str:
    """按采集日的报价均价走势，**按品类分开画线**。

    混算全库均价会被品类结构带偏：实测 12-17→12-18 土豆样本占比 41%→26%，
    混均价 4.24→5.14 看着涨 21%，按品类拆开是苹果 6.37→6.59、土豆 1.18→1.03。
    只有 1 个采集日时返回空串：一个点画不出趋势，画出来只是一根孤立的值，
    反而让人误以为"价格稳定"。调用方据此在 result.json 里写明原因。
    旧 result.json 的 price_trend 行没有「品类」列时，退回单条「均价」线，不崩。
    """
    if price_trend is None or price_trend.empty:
        return ""
    dates = sorted(price_trend["采集日"].dropna().unique().tolist())
    if len(dates) < 2:
        return ""
    has_cat = "品类" in price_trend.columns
    cats = (sorted(price_trend["品类"].dropna().unique().tolist())
            if has_cat else ["均价"])
    line = Line(init_opts=opts.InitOpts(width="1000px", height="440px"))
    line.add_xaxis(dates)
    for cat in cats:
        sub = price_trend[price_trend["品类"] == cat] if has_cat else price_trend
        by_date = dict(zip(sub["采集日"], sub["均价"]))
        line.add_yaxis(
            str(cat), [by_date.get(d) for d in dates],
            is_smooth=True, is_symbol_show=True, symbol_size=7,
            label_opts=opts.LabelOpts(is_show=False),
        )
    line.set_global_opts(
        title_opts=opts.TitleOpts(
            title="采集日均价走势（按品类）" if has_cat else "采集日均价走势",
            subtitle=(f"单位元/公斤；仅统计能拆出省份的报价；共 {len(dates)} 个采集日；"
                      "混算均价会被品类结构带偏，按品类分开画线")),
        yaxis_opts=opts.AxisOpts(name="元/公斤",
                                 splitline_opts=opts.SplitLineOpts(is_show=True)),
        xaxis_opts=opts.AxisOpts(name="采集日"),
        legend_opts=opts.LegendOpts(pos_top="10%"),
        tooltip_opts=opts.TooltipOpts(trigger="axis"))
    return _write(line, "price_trend.html")


# ---- 跨品类对比（2026-12-17 升级：品类从 1 个扩到 2 个后新增）----
def render_category_bar(by_category) -> str:
    """各品类均价与样本量对比。

    单品类时这张图没有意义（只有一根柱子），调用方按 len(df) < 2 跳过。
    品类扩到苹果 + 土豆后它回答的是"两类农产品在产地端的价格量级差多少"——
    土豆是 2~4 元/公斤的淀粉类，苹果是 5~10 元/公斤的鲜食水果，
    这个量级差本身就是农产品价格结构的一部分，比单看一个品类有信息量。
    """
    if by_category is None or by_category.empty or len(by_category) < 2:
        return ""
    data = by_category.sort_values("均价")
    bar = (
        Bar(init_opts=opts.InitOpts(width="880px", height="420px"))
        .add_xaxis(data["品类"].tolist())
        .add_yaxis("均价（元/公斤）", data["均价"].tolist())
        .add_yaxis("最低价", data["最低"].tolist())
        .add_yaxis("最高价", data["最高"].tolist())
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title="各品类均价对比",
                subtitle="单位统一为 元/公斤；仅统计条数达标的品类"),
            yaxis_opts=opts.AxisOpts(name="元/公斤"),
            xaxis_opts=opts.AxisOpts(name="品类"),
            tooltip_opts=opts.TooltipOpts(trigger="axis"),
            legend_opts=opts.LegendOpts(pos_top="6%"))
    )
    return _write(bar, "category_bar.html")


def render_cat_prov_bar(by_cat_prov) -> str:
    """同一省份里两个品类各卖什么价（分组柱状图）。

    只保留**两个品类都有样本**的省份：单边有数据的省份画出来是一根孤柱，
    读者会误以为"这个省只有一种农产品"，而事实是我们只采到了一种。
    这正是跨品类分析最容易出的假象，所以过滤条件写在函数里而不是交给图例解释。

    为什么这张图比"各省均价"更有价值：各省均价混了两个品类，
    土豆多的省份均价自然低——那是品类结构差异，不是地域价格差异。
    按品类分开后，同一根省份刻度上的两根柱子才是可比的。
    """
    if by_cat_prov is None or by_cat_prov.empty:
        return ""

    cats = list(dict.fromkeys(by_cat_prov["品类"].tolist()))
    if len(cats) < 2:
        return ""

    pivot = by_cat_prov.pivot_table(index="省份", columns="品类",
                                    values="均价", aggfunc="mean")
    pivot = pivot.dropna()          # 两个品类都有样本的省份才留
    if pivot.empty:
        return ""
    pivot = pivot.sort_values(cats[0])

    bar = Bar(init_opts=opts.InitOpts(width="1000px", height="480px"))
    bar.add_xaxis(pivot.index.tolist())
    for cat in cats:
        bar.add_yaxis(f"{cat}（元/公斤）", [round(v, 2) for v in pivot[cat].tolist()])
    bar.set_global_opts(
        title_opts=opts.TitleOpts(
            title="同省份跨品类均价对比",
            subtitle="只统计两个品类都有 ≥3 条报价的省份；单边有数据的省份不画，避免误读为「该省只有一种」"),
        yaxis_opts=opts.AxisOpts(name="元/公斤"),
        xaxis_opts=opts.AxisOpts(name="省份", axislabel_opts=opts.LabelOpts(rotate=45)),
        tooltip_opts=opts.TooltipOpts(trigger="axis"),
        legend_opts=opts.LegendOpts(pos_top="6%"))
    return _write(bar, "cat_prov_bar.html")

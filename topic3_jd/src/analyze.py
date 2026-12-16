"""
[INPUT]: 依赖 pyecharts 的 Scatter/Bar/Pie；依赖 db.query_stats 的聚合结果；依赖 common/chart_export 做离线化
[OUTPUT]: 导出 render_price_comment_scatter / render_brand_bar / render_ram_pie / render_value_top
[POS]: topic3_jd 的可视化层。散点图是课题核心（价格 vs 热度），用于筛"高性价比"
[PROTOCOL]: 更新本头后同步检查 topic3_jd/CLAUDE.md
"""

import sys
from pathlib import Path

from pyecharts import options as opts
from pyecharts.charts import Bar, Pie, Scatter

import config

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))
from chart_export import render_offline      # noqa: E402


def _write(chart, name: str) -> str:
    return render_offline(chart, config.OUTPUT_DIR, name)


def render_price_comment_scatter(items) -> str:
    """价格 vs 热度。左下角=便宜且热门，是高性价比区。
    热度口径不统一（评价数/销量/互动数），图例里说明，避免把销量误读成评价数。

    注意 pyecharts 的坑：Scatter 要画数值散点，add_xaxis 必须传空列表，
    数据全部走 add_yaxis 的 [x, y] 对，且 xaxis 显式设 type_="value"。
    若把 x 值也塞进 add_xaxis，echarts 会按类目轴解析，导致 y 被当成 x 的副本。
    """
    if items.empty:
        return ""
    df = items.dropna(subset=["price", "heat"])
    if df.empty:
        return ""
    pairs = [[round(float(r["price"]), 2), int(r["heat"])] for _, r in df.iterrows()]
    names = [f"{(r['title'] or '')[:28]}｜{r.get('heat_kind') or ''}"
             for _, r in df.iterrows()]
    scatter = (
        Scatter(init_opts=opts.InitOpts(width="1000px", height="500px"))
        .add_xaxis([])
        .add_yaxis("商品", pairs,
                   symbol_size=9,
                   label_opts=opts.LabelOpts(is_show=False))
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title="价格 vs 热度",
                subtitle="横轴价格，纵轴热度；左下角为高性价比区。热度优先取评价数，缺失时退回销量"),
            xaxis_opts=opts.AxisOpts(name="价格（元）", type_="value",
                                     splitline_opts=opts.SplitLineOpts(is_show=True)),
            # 热度是长尾分布：中位数 1 万，最高 100 万，跨两个数量级。
            # 线性轴下 90% 的点会挤在底部一条线上，图等于废掉。对数轴让各档位都展开。
            yaxis_opts=opts.AxisOpts(name="热度（对数轴）", type_="log",
                                     splitline_opts=opts.SplitLineOpts(is_show=True)),
            tooltip_opts=opts.TooltipOpts(trigger="item"))
    )
    return _write(scatter, "price_comment_scatter.html")


def render_brand_bar(by_brand) -> str:
    if by_brand.empty:
        return ""
    bar = (
        Bar(init_opts=opts.InitOpts(width="1000px", height="440px"))
        .add_xaxis(by_brand["品牌"].tolist())
        .add_yaxis("均价（元）", by_brand["均价"].tolist())
        .set_global_opts(
            title_opts=opts.TitleOpts(title="各品牌均价对比",
                                      subtitle="仅统计在售数≥2 的品牌"),
            yaxis_opts=opts.AxisOpts(name="元"),
            xaxis_opts=opts.AxisOpts(axislabel_opts=opts.LabelOpts(rotate=35)),
            tooltip_opts=opts.TooltipOpts(trigger="axis"))
    )
    return _write(bar, "brand_bar.html")


def render_ram_pie(items) -> str:
    """内存容量分布：反映市场主流配置。"""
    if items.empty:
        return ""
    counts = items["ram_gb"].dropna().astype(int).value_counts().sort_index()
    if counts.empty:
        return ""
    pairs = [(f"{int(k)} GB", int(v)) for k, v in counts.items()]
    pie = (
        Pie(init_opts=opts.InitOpts(width="760px", height="420px"))
        .add("商品数", pairs, radius=["30%", "60%"])
        .set_global_opts(
            title_opts=opts.TitleOpts(title="内存容量分布"),
            legend_opts=opts.LegendOpts(orient="vertical", pos_top="12%", pos_left="2%"))
        .set_series_opts(label_opts=opts.LabelOpts(formatter="{b}: {c} 款"))
    )
    return _write(pie, "ram_pie.html")


def render_value_top(items, top: int = 12) -> str:
    """高性价比：热度高于中位数、价格低于中位数。"""
    if items.empty or "heat" not in items.columns:
        return ""
    df = items.dropna(subset=["price", "heat"])
    if len(df) < 4:
        return ""
    med_price = df["price"].median()
    med_heat = df["heat"].median()
    pick = df[(df["price"] <= med_price) & (df["heat"] >= med_heat)]
    pick = pick.sort_values("heat", ascending=False).head(top)
    if pick.empty:
        return ""
    labels = [f"{(r['title'] or '')[:16]}…" for _, r in pick.iterrows()]
    bar = (
        Bar(init_opts=opts.InitOpts(width="1000px", height="460px"))
        .add_xaxis(labels)
        .add_yaxis("价格（元）", pick["price"].round(0).astype(int).tolist())
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title=f"高性价比 TOP{len(pick)}",
                subtitle="筛选条件：价格≤中位数 且 热度≥中位数"),
            yaxis_opts=opts.AxisOpts(name="元"),
            xaxis_opts=opts.AxisOpts(axislabel_opts=opts.LabelOpts(rotate=40)),
            tooltip_opts=opts.TooltipOpts(trigger="axis"))
    )
    return _write(bar, "value_top.html")

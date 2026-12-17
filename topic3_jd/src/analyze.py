"""
[INPUT]: 依赖 pyecharts 的 Scatter/Bar/Pie/Line；依赖 pandas 判断缺失值；
         依赖 db.query_stats 的聚合结果；依赖 common/chart_export 做离线化
[OUTPUT]: 导出 render_price_comment_scatter / render_brand_bar（按渠道拆三组）/
          render_ram_pie / render_value_top / render_price_trend / render_model_bar /
          render_series_spread / render_keyword_bar / render_price_change
[POS]: topic3_jd 的可视化层。散点图是课题核心（价格 vs 热度），用于筛"高性价比"；
       走势图与降价榜都读历史表，只有 1 个采集日时降级返回空串
[PROTOCOL]: 更新本头后同步检查 topic3_jd/CLAUDE.md
"""

import sys
from pathlib import Path

import pandas as pd
from pyecharts import options as opts
from pyecharts.charts import Bar, Line, Pie, Scatter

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
    """各品牌均价，按渠道拆成两组柱。

    为什么必须拆：品牌均价混着渠道构成。实测华硕 76% 的样本是自营（ROG 旗舰店），
    联想只有 14%。自营卖高配、第三方卖老款低配，混着算会得出「华硕比联想贵 20%」，
    只算第三方则是「华硕比联想便宜 31%」——同一个数据两个相反结论。
    副标题写明自营占比，读者才知道这两组柱为什么差这么远。
    """
    if by_brand.empty:
        return ""
    brands = by_brand["品牌"].tolist()
    overall = [None if pd.isna(v) else int(v) for v in by_brand["均价"]]
    direct = [None if pd.isna(v) else int(v) for v in by_brand["自营均价"]]
    third = [None if pd.isna(v) else int(v) for v in by_brand["第三方均价"]]
    shares = "、".join(f"{b}{int(s)}%" for b, s in
                       zip(brands, by_brand["自营占比"]))
    bar = (
        Bar(init_opts=opts.InitOpts(width="1000px", height="460px"))
        .add_xaxis(brands)
        .add_yaxis("全量均价", overall)
        .add_yaxis("自营均价", direct)
        .add_yaxis("第三方均价", third)
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title="各品牌均价对比（按渠道拆分）",
                subtitle=f"仅统计在售数≥2 的品牌；自营占比：{shares}"),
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


def render_price_trend(price_trend) -> str:
    """按采集日的均价走势。

    只有 1 个采集日时返回空串：一个点画不出趋势，画出来只是一根孤立的值，
    反而让人误以为"价格稳定"。调用方据此在 result.json 里写明原因。
    历史表是 2026-12-17 才加的，此前采集的数据不在里面，因此首次跑必然是单点。
    """
    if price_trend is None or price_trend.empty or len(price_trend) < 2:
        return ""
    dates = price_trend["采集日"].tolist()
    line = (
        Line(init_opts=opts.InitOpts(width="1000px", height="420px"))
        .add_xaxis(dates)
        .add_yaxis("均价", price_trend["均价"].tolist(), is_smooth=True,
                   markpoint_opts=opts.MarkPointOpts(
                       data=[opts.MarkPointItem(type_="max", name="最高"),
                             opts.MarkPointItem(type_="min", name="最低")]))
        .add_yaxis("最低价", price_trend["最低"].tolist(), is_smooth=True,
                   label_opts=opts.LabelOpts(is_show=False))
        .add_yaxis("最高价", price_trend["最高"].tolist(), is_smooth=True,
                   label_opts=opts.LabelOpts(is_show=False))
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title="采集日均价走势",
                subtitle=f"仅统计全新商品；共 {len(price_trend)} 个采集日"),
            yaxis_opts=opts.AxisOpts(name="元",
                                     splitline_opts=opts.SplitLineOpts(is_show=True)),
            xaxis_opts=opts.AxisOpts(name="采集日"),
            tooltip_opts=opts.TooltipOpts(trigger="axis"))
    )
    return _write(line, "price_trend.html")


def render_model_bar(by_model, top: int = 15) -> str:
    """具体型号的均价排行（2026-12-17 新增）。

    系列（拯救者）是产品线，型号（Y7000P）才是买家真正下单的那一款。
    方案原文要求「品牌与型号」，这张图就是型号维度的交付物。
    横向柱：型号名长，竖排标签会挤成一团；横向时标签水平可读。
    """
    if by_model is None or by_model.empty:
        return ""
    df = by_model.sort_values("均价", ascending=False).head(top).iloc[::-1]
    labels = []
    for _, r in df.iterrows():
        series = r["系列"] if isinstance(r["系列"], str) else ""
        labels.append(f"{r['品牌']} {series} {r['型号']}".replace("  ", " "))
    bar = (
        Bar(init_opts=opts.InitOpts(width="1000px", height=max(420, 28 * len(df) + 120)))
        .add_xaxis(labels)
        .add_yaxis("均价（元）", df["均价"].astype(int).tolist(),
                   label_opts=opts.LabelOpts(position="right"))
        .reversal_axis()
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title=f"型号均价 TOP{len(df)}",
                subtitle="仅统计全新、同型号在售数≥2 的商品"),
            xaxis_opts=opts.AxisOpts(name="元"),
            yaxis_opts=opts.AxisOpts(
                axislabel_opts=opts.LabelOpts(font_size=11)),
            tooltip_opts=opts.TooltipOpts(trigger="axis"))
    )
    return _write(bar, "model_bar.html")


def render_price_change(price_change, top: int = 12) -> str:
    """跨采集日的降价/涨价排行（2026-12-17 新增）。

    方案原文是「比价**与监控**」。比价是同一时刻不同商品的价格对比，
    监控是同一商品在不同时刻的价格变化——后者此前完全缺失：
    `price_trend` 只画均价一条线，看不出"哪一款在降"。

    只取最近两个采集日：跨多日比较会被断采污染（某天没采到是缺失，不是价格变了）。
    降幅最大的取 top 条，负值表示降价，用横向柱让标题可读。
    """
    if price_change is None or price_change.empty:
        return ""
    df = price_change.head(top).iloc[::-1]
    labels = [f"{(r['标题'] or '')[:18]}…" for _, r in df.iterrows()]
    bar = (
        Bar(init_opts=opts.InitOpts(width="1000px", height=max(420, 30 * len(df) + 130)))
        .add_xaxis(labels)
        .add_yaxis("价差（元）", df["价差"].astype(int).tolist(),
                   label_opts=opts.LabelOpts(position="right"))
        .reversal_axis()
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title=f"降价幅度 TOP{len(df)}",
                subtitle=f"最近两个采集日对比（{df['前采集日'].iloc[0]} → "
                         f"{df['现采集日'].iloc[0]}）；负值=降价"),
            xaxis_opts=opts.AxisOpts(name="元"),
            yaxis_opts=opts.AxisOpts(axislabel_opts=opts.LabelOpts(font_size=11)),
            tooltip_opts=opts.TooltipOpts(trigger="axis"))
    )
    return _write(bar, "price_change.html")


def render_series_spread(series_spread, top: int = 12) -> str:
    """同系列内的价格跨度：最贵型号减最便宜型号。

    这张图回答「同一产品线内部的价格分层有多宽」。价差越大，说明该系列
    靠配置拉开档位（买的时候必须看型号）；价差越小，说明该系列是单一配置。
    """
    if series_spread is None or series_spread.empty:
        return ""
    df = series_spread.head(top)
    labels = [f"{r['品牌']} {r['系列']}" for _, r in df.iterrows()]
    bar = (
        Bar(init_opts=opts.InitOpts(width="1000px", height="440px"))
        .add_xaxis(labels)
        .add_yaxis("最低价", df["最低"].astype(int).tolist(), stack="价差")
        .add_yaxis("价差", df["价差"].astype(int).tolist(), stack="价差")
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title="同系列内价格跨度 TOP",
                subtitle="柱体总高=最高价；下段=最低价，上段=价差；仅全新"),
            yaxis_opts=opts.AxisOpts(name="元"),
            xaxis_opts=opts.AxisOpts(axislabel_opts=opts.LabelOpts(rotate=30)),
            tooltip_opts=opts.TooltipOpts(trigger="axis"))
    )
    return _write(bar, "series_spread.html")


def render_keyword_bar(by_keyword) -> str:
    """不同关键词的均价对比（2026-12-17 新增）。

    扩到两个关键词后才有意义：笔记本电脑（泛）与游戏本（细分）的均价差，
    直接量化「细分品类溢价」。只有一个关键词时返回空串。
    """
    if by_keyword is None or len(by_keyword) < 2:
        return ""
    bar = (
        Bar(init_opts=opts.InitOpts(width="880px", height="420px"))
        .add_xaxis(by_keyword["关键词"].tolist())
        .add_yaxis("均价（元）", by_keyword["均价"].astype(int).tolist())
        .add_yaxis("最低价", by_keyword["最低"].astype(int).tolist(),
                   label_opts=opts.LabelOpts(is_show=False))
        .add_yaxis("最高价", by_keyword["最高"].astype(int).tolist(),
                   label_opts=opts.LabelOpts(is_show=False))
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title="关键词均价对比",
                subtitle="同一平台、同一次采集；仅统计全新"),
            yaxis_opts=opts.AxisOpts(name="元"),
            xaxis_opts=opts.AxisOpts(name="搜索关键词"),
            tooltip_opts=opts.TooltipOpts(trigger="axis"))
    )
    return _write(bar, "keyword_bar.html")

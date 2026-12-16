"""
[INPUT]: 依赖 pyecharts 的 Line/Pie/Bar 与 pandas DataFrame；依赖 common/chart_export 做离线化
[OUTPUT]: 导出 render_temp_trend(df)、render_weather_pie(df)、render_advice_bar(advice)，均写 HTML 到 output/
[POS]: topic1_weather 的可视化层。只读 DataFrame/列表，不访问网络与数据库
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import sys
from pathlib import Path

from pyecharts import options as opts
from pyecharts.charts import Bar, Line, Pie

import config

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))
from chart_export import render_offline      # noqa: E402


def _write(chart, name: str) -> str:
    return render_offline(chart, config.OUTPUT_DIR, name)


def render_temp_trend(df) -> str:
    """最高/最低气温双折线，带面积填充，直观看出温差带。"""
    dates = df["forecast_date"].tolist()
    line = (
        Line(init_opts=opts.InitOpts(width="1000px", height="420px"))
        .add_xaxis(dates)
        .add_yaxis("最高气温", df["high_temp"].tolist(), is_smooth=True,
                   markpoint_opts=opts.MarkPointOpts(
                       data=[opts.MarkPointItem(type_="max", name="最高")]))
        .add_yaxis("最低气温", df["low_temp"].tolist(), is_smooth=True,
                   markpoint_opts=opts.MarkPointOpts(
                       data=[opts.MarkPointItem(type_="min", name="最低")]),
                   markline_opts=opts.MarkLineOpts(
                       data=[opts.MarkLineItem(y=0, name="冰点")]))
        .set_global_opts(
            title_opts=opts.TitleOpts(title="未来 7 天气温趋势", subtitle="数据源：中国气象局"),
            yaxis_opts=opts.AxisOpts(name="℃", splitline_opts=opts.SplitLineOpts(is_show=True)),
            xaxis_opts=opts.AxisOpts(name="日期"),
            tooltip_opts=opts.TooltipOpts(trigger="axis"))
    )
    return _write(line, "temp_trend.html")


def render_weather_pie(df) -> str:
    """天气现象分布：把白天与夜间现象合并计数。"""
    counts: dict[str, int] = {}
    for col in ("day_text", "night_text"):
        for v in df[col].dropna():
            counts[v] = counts.get(v, 0) + 1
    pie = (
        Pie(init_opts=opts.InitOpts(width="720px", height="420px"))
        .add("出现次数", sorted(counts.items(), key=lambda kv: -kv[1]),
             radius=["35%", "62%"])
        .set_global_opts(
            title_opts=opts.TitleOpts(title="天气现象分布"),
            legend_opts=opts.LegendOpts(orient="vertical", pos_top="12%", pos_left="2%"))
        .set_series_opts(label_opts=opts.LabelOpts(formatter="{b}: {c} 次"))
    )
    return _write(pie, "weather_pie.html")


def render_advice_bar(advice: list[dict]) -> str:
    """出行适宜度条形图，低分项红色警示。"""
    dates = [a["date"][5:] for a in advice]
    scores = [a["score"] for a in advice]
    bar = (
        Bar(init_opts=opts.InitOpts(width="1000px", height="380px"))
        .add_xaxis(dates)
        .add_yaxis("出行适宜度", scores,
                   itemstyle_opts=opts.ItemStyleOpts(
                       color="#5470c6"),
                   markline_opts=opts.MarkLineOpts(
                       data=[opts.MarkLineItem(y=80, name="良好线")]))
        .set_global_opts(
            title_opts=opts.TitleOpts(title="逐日出行适宜度评分"),
            yaxis_opts=opts.AxisOpts(name="分", max_=110),
            xaxis_opts=opts.AxisOpts(name="日期（月-日）"),
            tooltip_opts=opts.TooltipOpts(trigger="axis"))
    )
    return _write(bar, "advice_bar.html")

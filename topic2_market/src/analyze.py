"""
[INPUT]: 依赖 pyecharts 的 Bar/Boxplot/Pie；依赖 pandas 聚合结果；依赖 common/chart_export 做离线化
[OUTPUT]: 导出 render_prov_bar / render_price_box / render_city_top / render_dist_table / render_dist_pie 与 price_bins，均写 HTML 到 output/
[POS]: topic2_market 的可视化层。只读聚合表，不碰网络与数据库
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import sys
from pathlib import Path

from pyecharts import options as opts
from pyecharts.charts import Bar, Boxplot, Pie

import config

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))
from chart_export import render_offline      # noqa: E402


def _write(chart, name: str) -> str:
    return render_offline(chart, config.OUTPUT_DIR, name)


def render_prov_bar(df) -> str:
    """各省均价横向对比。地域差异是课题的核心结论，因此单独一张。"""
    if df.empty:
        return ""
    data = df.sort_values("均价")
    bar = (
        Bar(init_opts=opts.InitOpts(width="1000px", height="460px"))
        .add_xaxis(data["省份"].tolist())
        .add_yaxis("均价（元/公斤）", data["均价"].tolist())
        .add_yaxis("最低价", data["最低"].tolist(), stack=None)
        .set_global_opts(
            title_opts=opts.TitleOpts(
                title="各省份同品种均价对比",
                subtitle="单位统一换算为 元/公斤；仅统计条数≥3 的省份"),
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
    """
    if all_prices.empty or "prov_short" not in all_prices.columns:
        return ""

    def q(s, p):
        k = (len(s) - 1) * p
        lo, hi = int(k), min(int(k) + 1, len(s) - 1)
        return s[lo] + (s[hi] - s[lo]) * (k - lo)

    groups = []
    for prov, g in all_prices.dropna(subset=["price_kg", "prov_short"]).groupby("prov_short"):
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
                title="各省苹果价格分布箱线图",
                subtitle=f"仅统计条数≥{min_n} 的省份；箱体为四分位区间，中线为中位数"),
            yaxis_opts=opts.AxisOpts(name="元/公斤"),
            xaxis_opts=opts.AxisOpts(name="省份"),
            tooltip_opts=opts.TooltipOpts(trigger="item"))
    )
    return _write(box, "price_box.html")


def render_city_top(df, top: int = 15) -> str:
    """均价最高的城市 TOP N，用于找出"高价产地"。"""
    if df.empty:
        return ""
    data = df.head(top)
    labels = [f"{r['省份'] or ''}{r['城市'] or ''}" for _, r in data.iterrows()]
    bar = (
        Bar(init_opts=opts.InitOpts(width="1000px", height="440px"))
        .add_xaxis(labels)
        .add_yaxis("均价（元/公斤）", data["均价"].tolist())
        .set_global_opts(
            title_opts=opts.TitleOpts(title=f"均价最高的 {top} 个城市",
                                      subtitle="仅统计条数≥2 的城市"),
            yaxis_opts=opts.AxisOpts(name="元/公斤"),
            xaxis_opts=opts.AxisOpts(axislabel_opts=opts.LabelOpts(rotate=40)),
            tooltip_opts=opts.TooltipOpts(trigger="axis"))
    )
    return _write(bar, "city_top.html")


# ---- 价格区间切分 ----
# 方案要求「价格区间分布表」，饼图只是它的可视化。两者必须用同一套分箱，
# 否则表格和图上对不上号。因此把 bins/labels 与统计逻辑抽出来共用。
_PRICE_BINS = [0, 2, 4, 6, 8, 10, 15, 20, 30, 50, 500]
_PRICE_LABELS = ["0-2", "2-4", "4-6", "6-8", "8-10", "10-15",
                 "15-20", "20-30", "30-50", "50+"]


def price_bins(all_prices) -> list[dict]:
    """按固定区间统计条数与占比。返回 [{区间, 条数, 占比}]，空区间也保留（表要完整）。"""
    vals = all_prices["price_kg"].dropna().tolist()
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


def render_dist_table(all_prices) -> str:
    """价格区间分布表（方案原文要求的是「表」，不是饼图）。

    用 HTML 表格而不是 pyecharts：表格要能被复制进报告、能直接读数字，
    图表做不到这两件事。样式内联，离线双击即可打开。
    """
    rows = price_bins(all_prices)
    total = sum(r["条数"] for r in rows)
    if total == 0:
        return ""

    peak = max(rows, key=lambda r: r["条数"])          # 条数最多的一档
    body = "\n".join(
        "<tr{cls}><td>{区间}</td><td class='num'>{条数}</td>"
        "<td class='num'>{占比}%</td></tr>".format(
            cls=" class='peak'" if r["区间"] == peak["区间"] else "", **r)
        for r in rows)

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>价格区间分布表</title>
<style>
  body {{ font-family: system-ui, -apple-system, "PingFang SC", sans-serif;
         margin: 28px; color: #1f2329; background: #fff; }}
  h1 {{ font-size: 20px; margin: 0 0 6px; }}
  .sub {{ color: #646a73; font-size: 13px; margin-bottom: 18px; }}
  table {{ border-collapse: collapse; width: 520px; font-size: 14px; }}
  th, td {{ border: 1px solid #dee0e3; padding: 8px 12px; text-align: left; }}
  th {{ background: #f5f6f7; font-weight: 600; }}
  td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  tr.peak td {{ background: #e8f3ff; font-weight: 600; }}
  .note {{ margin-top: 14px; font-size: 12px; color: #646a73; }}
</style></head><body>
<h1>价格区间分布表</h1>
<div class="sub">共 {total} 条报价，单位统一为元/公斤；浅蓝底为条数最多的一档（{peak["区间"]}，占 {peak["占比"]}%）</div>
<table>
  <thead><tr><th>价格区间</th><th style="text-align:right">条数</th>
  <th style="text-align:right">占比</th></tr></thead>
  <tbody>
{body}
  </tbody>
</table>
<div class="note">分箱规则：左闭右开。与「价格区间分布」饼图使用同一套区间，数字可互相对照。</div>
</body></html>"""
    path = config.OUTPUT_DIR / "dist_table.html"
    path.write_text(html, encoding="utf-8")
    return str(path)


def render_dist_pie(all_prices) -> str:
    """把连续价格切成区间，看市场主流价位落在哪一档。与分布表共用 price_bins。"""
    if all_prices.empty:
        return ""
    rows = price_bins(all_prices)
    pairs = [(r["区间"], r["条数"]) for r in rows if r["条数"]]
    if not pairs:
        return ""
    pie = (
        Pie(init_opts=opts.InitOpts(width="820px", height="440px"))
        .add("条数", pairs, radius=["30%", "60%"])
        .set_global_opts(
            title_opts=opts.TitleOpts(title="价格区间分布"),
            legend_opts=opts.LegendOpts(orient="vertical", pos_top="12%", pos_left="2%"))
        .set_series_opts(label_opts=opts.LabelOpts(formatter="{b}: {c} 条"))
    )
    return _write(pie, "dist_pie.html")

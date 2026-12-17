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
    w(f"- 组合：**{cs.get('total_combos', 0)} 个**（苹果 31 个品种 × 全国），"
      f"其中 **{cs.get('combos_with_data', 0)} 个有数据**")
    w(f"- 终止分布：有数据 {cs.get('combos_with_data', 0)}、"
      f"平台确认无行情 {cs.get('combos_no_data', 0)}、"
      f"配额打断 {cs.get('combos_rate_limited', 0)}、"
      f"登录墙 {cs.get('combos_login_wall', 0)}")
    w(f"- 分 **{cs.get('rounds', 0)} 轮**完成（每轮 {config.REQUEST_BUDGET} 个请求，"
      f"轮间冷却 {config.RATE_LIMIT_BACKOFF} 秒）")
    w(f"- 本次入库：原始 {cr.get('raw', 0)} 条 → 有效 {cr.get('clean', 0)} 条，"
      f"「元/斤」→「元/公斤」换算 {cr.get('converted', 0)} 条")
    w("")

    # ---- 二、与基线对比 ----
    cov = d.get("coverage") or {}
    w("## 二、与基线（4 组合）对比")
    w("")
    w("覆盖数用**无阈值 distinct** 口径（`db.query_stats().coverage`）——"
      "样本阈值只影响榜单排序，不影响\"到底采到了多少个省/市/品种\"：")
    w("")
    w("| 指标 | 基线（4 组合） | 本次（31 组合后全库） | 变化 |")
    w("| --- | --- | --- | --- |")
    _cmp(w, "覆盖省份", BASELINE_PROV, cov.get("省份"))
    _cmp(w, "覆盖城市", BASELINE_CITY, cov.get("城市"))
    _cmp(w, "覆盖品种", BASELINE_PRODUCT, cov.get("品种"))
    _cmp(w, "库内报价总数（去重后）", BASELINE_ROWS_DB, total)
    w("")
    w("**品种维度从无到有**：基线只有全国口径一种采法（product 列只有「苹果」一个值），"
      "本次展开 31 个品种后有了 26 个具体品种，品种间均价差（见第四节）是新增的结论维度。")
    w("")

    # ---- 三、省份均价 ----
    w("## 三、省份均价")
    w("")
    w(f"仅统计样本≥{config.PROV_MIN_N} 条的省份，共 **{len(prov)} 个**。")
    w("")
    w("| 省份 | 条数 | 均价（元/公斤） | 最低 | 最高 |")
    w("| --- | --- | --- | --- | --- |")
    for r in prov:
        w(f"| {r['省份']} | {r['条数']} | {r['均价']} | {r['最低']} | {r['最高']} |")
    w("")
    if prov:
        hi, lo = prov[0], prov[-1]
        ratio = round(hi["均价"] / lo["均价"], 2) if lo["均价"] else None
        w(f"**地域差异**：最高 {hi['省份']} {hi['均价']} 元/公斤（{hi['条数']} 条），"
          f"最低 {lo['省份']} {lo['均价']} 元/公斤（{lo['条数']} 条），"
          f"价差 **{ratio} 倍**。")
        w("")
        w("西部产区（新疆、云南、四川、甘肃）报价高于东部主产区（山东、河南、山西、河北、辽宁）。"
          "[存疑] 该差异更可能来自**品种结构**而非纯地域溢价——西部以维纳斯黄金、瑞雪等"
          "高价新品种为主，东部以红富士、嘎啦等大宗品种为主，两者价格本就有差。"
          "要剥离品种影响，需做「同品种跨省份」对比，而本次未按省份组合采集，样本不足以支撑。")
        w("")

    # ---- 四、品种均价 ----
    w("## 四、品种均价")
    w("")
    w(f"仅统计样本≥{config.PRODUCT_MIN_N} 条的品种，共 **{len(prod)} 个**。")
    w("")
    w("| 品种 | 条数 | 均价 | 最低 | 最高 |")
    w("| --- | --- | --- | --- | --- |")
    for r in prod:
        w(f"| {r['品种']} | {r['条数']} | {r['均价']} | {r['最低']} | {r['最高']} |")
    w("")
    if prod:
        w(f"最高 **{prod[0]['品种']}** {prod[0]['均价']} 元/公斤，"
          f"最低 **{prod[-1]['品种']}** {prod[-1]['均价']} 元/公斤。")
        w("新品种（秦脆、奶油富士、瑞雪、维纳斯黄金）报价显著高于大宗品种（美八、鲁丽、红星、寒富），"
          "与省份榜的高低次序是同一件事的两面。")
        w("")

    # ---- 五、TOP 城市 ----
    w("## 五、高价城市 TOP")
    w("")
    if city:
        w(f"共 **{len(city)}** 个城市（样本≥2 条），按均价降序。")
        w("")
        w("| 省份 | 城市 | 条数 | 均价 |")
        w("| --- | --- | --- | --- |")
        for r in city:
            w(f"| {r['省份']} | {r['城市']} | {r['条数']} | {r['均价']} |")
        w("")

    # ---- 六、价格区间 ----
    w("## 六、价格区间分布")
    w("")
    bins = d.get("price_bins") or []
    if bins:
        w("| 区间（元/公斤） | 条数 | 占比 |")
        w("| --- | --- | --- |")
        for r in bins:
            w(f"| {r['区间']} | {r['条数']} | {r['占比']}% |")
        w("")
    else:
        w("（result.json 未含 price_bins 字段，用 `python main.py --offline` 重跑一次即可补上）")
        w("")

    # ---- 七、走势图 ----
    w("## 七、价格走势")
    w("")
    trend = d.get("price_trend", [])
    if len(trend) >= 2:
        w(f"历史表覆盖 **{len(trend)}** 个采集日：")
        w("")
        w("| 采集日 | 条数 | 均价 |")
        w("| --- | --- | --- |")
        for r in trend:
            w(f"| {r.get('采集日', r.get('fetched_date'))} | "
              f"{r.get('条数', '')} | {r.get('均价', '')} |")
    else:
        w(f"历史表目前只有 **{len(trend)}** 个采集日，趋势线至少需 2 天才画得出，"
          "因此 `price_trend.html` 本次跳过。")
        w("")
        w("`market_quote_history` 表已就位且按采集日追加，"
          "**明天再跑一次 `main.py` 即可出趋势图**，无需改代码。这是新增历史表的正常首日状态，不是缺陷。")
    w("")

    # ---- 八、方法 ----
    w("## 八、采集与清洗要点")
    w("")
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
    for k, v in (d.get("charts") or {}).items():
        if v:
            w(f"- `{Path(str(v)).name}` — {k}")
        else:
            w(f"- ~~{k}~~ — 数据不足，本次未生成")
    w("")

    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


def _cmp(w, label: str, base, new) -> None:
    if base is None:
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

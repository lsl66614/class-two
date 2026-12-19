"""
[INPUT]: 读 output/result.json（由 main 落盘），不查库、不联网
[OUTPUT]: 写 output/report.md；导出 render_report(result_path, out_path)
[POS]: topic1_weather 的报告层。图是给人看趋势的，报告是给人引用的：
       每个数字都要能指回 result.json 的字段，不在此处重新计算或补推测
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import json
from pathlib import Path

import config

# 评分分档的文案。阈值与 advice._PENALTY 无关——那是扣分权重，
# 这里只负责把最终分数翻译成人话，两者不要混为一谈。
_SCORE_BANDS = [
    (90, "优", "天气平稳，正常出行"),
    (75, "良", "有小幅不利因素，注意对应提示"),
    (60, "中", "出行有明显阻碍，建议调整计划"),
    (0, "差", "不利因素叠加，非必要不外出"),
]


def _band(score: int) -> tuple[str, str]:
    for floor, name, tip in _SCORE_BANDS:
        if score >= floor:
            return name, tip
    return "差", "非必要不外出"


def render_report(result_path: Path | None = None,
                  out_path: Path | None = None) -> Path:
    """从 result.json 生成 Markdown 报告。"""
    result_path = Path(result_path or config.OUTPUT_DIR / "result.json")
    out_path = Path(out_path or config.OUTPUT_DIR / "report.md")
    d = json.loads(result_path.read_text(encoding="utf-8"))

    advice = d.get("advice") or []
    summary = d.get("summary") or {}
    alarms = d.get("alarms") or {}
    drift = d.get("drift") or {}
    cr = d.get("clean_report") or {}
    charts = d.get("charts") or {}

    lines: list[str] = []
    w = lines.append

    w(f"# 课题一 {d.get('city', '未知')} 城市天气与出行建议")
    w("")
    w(f"> 生成时间：{d.get('generated_at', '未知')}  |  数据源：中国气象局 "
      f"`weather.cma.cn`  |  站点 {config.STATION_ID}")
    w("")
    if cr.get("all_dates_bad"):
        # 温度/风字段都齐，唯独日期把全部行剔光——平台改了日期格式。
        # 没有这条告警，「有效 0 条」会被当成正常的数据质量剔除。
        w("> **告警：全部行的日期解析失败**（原始 "
          f"{cr.get('raw', 0)} 条，日期坏 {cr.get('dropped_invalid_date', 0)} 条）。"
          "疑似平台改了日期格式（如「2026年12月18日」），本轮产出为空。"
          "请人工核对接口返回格式后调整 `clean.py` 的日期解析。")
        w("")
    if cr.get("missing_field"):
        w(f"> **提示：接口缺字段**（{cr.get('missing_field', 0)} 行已兜底为空串）。"
          "接口可能改版，请核对 `fetcher.py` 的字段清单。")
        w("")

    # ---- 一、官方预警 ----
    # 放在最前面：气象台已经发布的东西比我们按阈值算出来的更权威。
    # 官方说暴雪而我们算出"适宜出行"时，读者必须先看到官方那一条。
    w("## 一、官方预警")
    w("")
    if alarms.get("n"):
        # headline 本身已含条数与最高级别，不再在前面重复拼一次
        w(alarms.get("headline") or f"共 {alarms['n']} 条预警")
        w("")
        w("| 类型 | 级别 | 标题 | 生效时间 |")
        w("| --- | --- | --- | --- |")
        for a in alarms.get("alarms") or []:
            w(f"| {a.get('type') or '-'} | {a.get('level') or '-'} | "
              f"{a.get('title') or '-'} | {a.get('effective') or '-'} |")
        w("")
        if alarms.get("conflict"):
            w("> **口径冲突**：以上预警没有一条能对应到未来 7 天的预报里。")
            w("> 这通常意味着预报尚未反映实际天气，或预警的影响时段在 7 天之外。")
            w("> **出行请以官方预警为准**，不要只看下面的适宜度评分。")
            w("")
        unmatched = alarms.get("unmatched") or []
        if unmatched and not alarms.get("conflict"):
            w(f"其中 {len(unmatched)} 条未匹配到具体预报日："
              + "、".join(f"{a.get('type')}({a.get('level')})" for a in unmatched))
            w("")
    else:
        w("当前无官方预警。")
        w("")

    # ---- 二、出行结论 ----
    w("## 二、出行结论")
    w("")
    best, worst = summary.get("best_day"), summary.get("worst_day")
    if best:
        name, tip = _band(best["score"])
        w(f"- **最适宜**：{best['date']}（{best['day_text']}）"
          f"{best['high']}℃ / {best['low']}℃，评分 **{best['score']}**（{name}）—— {tip}")
    if worst:
        name, tip = _band(worst["score"])
        w(f"- **最不利**：{worst['date']}（{worst['day_text']}），"
          f"评分 **{worst['score']}**（{name}）—— {tip}")
    rain = summary.get("rain_days") or []
    w(f"- **需带伞**：{'、'.join(rain) if rain else '无降水日'}")
    w(f"- **均温**：最高 {summary.get('avg_high')}℃ / 最低 {summary.get('avg_low')}℃")
    w("")

    # ---- 三、逐日建议 ----
    w("## 三、逐日建议")
    w("")
    w("| 日期 | 白天 | 夜间 | 最高/最低 | 评分 | 命中标签 |")
    w("| --- | --- | --- | --- | --- | --- |")
    for a in advice:
        tags = "、".join(a.get("tags") or [])
        w(f"| {a['date']} | {a.get('day_text', '-')} | {a.get('night_text', '-')} | "
          f"{a.get('high')}/{a.get('low')}℃ | {a['score']} | {tags} |")
    w("")

    w("### 建议原文")
    w("")
    for a in advice:
        name, _ = _band(a["score"])
        w(f"**{a['date']}（{a.get('day_text', '-')}，{a['score']} 分 · {name}）**")
        w("")
        w(f"> {a.get('advice') or '—'}")
        w("")

    # ---- 四、预报漂移 ----
    w("## 四、预报漂移")
    w("")
    if drift.get("ready"):
        src = drift.get("sources") or {}
        w(f"{drift['summary'].get('headline', '')}")
        w("")
        w(f"- 采集日：{'、'.join(drift.get('fetch_days') or [])}")
        w(f"- 采集时次：{len(drift.get('fetch_slots') or [])} 个")
        if src.get("has_demo"):
            w(f"- **数据来源：{src.get('live', 0)} 个真实采集时次 + "
              f"{src.get('demo', 0)} 个演示时次**")
            w("")
            w(f"> ⚠️ 演示时次（{'、'.join(src.get('demo_slots') or [])}）"
              f"由 `seed_drift_demo.py` 回填，**不是真实采集**。")
            w("> 报告与答辩中必须声明这一点。清除演示数据："
              "`python src/seed_drift_demo.py --purge`")
            w("")
        changed = drift.get("changed_targets") or []
        if changed:
            w(f"**{len(changed)} 个目标日的预报被改口**：")
            w("")
            w("| 目标日 | 版本数 | 最高温 | 最低温 | 天气现象 |")
            w("| --- | --- | --- | --- | --- |")
            for t in changed:
                w(f"| {t['forecast_date']} | {t['n_versions']} | "
                  f"{t['high_first']}→{t['high_last']} | "
                  f"{t['low_first']}→{t['low_last']} | "
                  f"{t['text_first']}→{t['text_last']} |")
            w("")
    else:
        w(f"本次跳过：{drift.get('reason', '原因未知')}")
        w("")
        w("> 这是正常状态，不是错误。只有 1 个采集日时，同一目标日只有一个版本，"
          "无从比较。定时调度跨天运行后自然会有数据。")
        w("")

    # ---- 五、图表 ----
    w("## 五、图表")
    w("")
    names = {
        "temp_trend": "气温趋势（双折线，含冰点标线）",
        "weather_pie": "天气现象分布（白天 + 夜间合并计数）",
        "advice_bar": "逐日出行适宜度（80 分为良好线）",
        "forecast_drift": "预报漂移（每条线一个采集时次）",
    }
    # drift.chart 与 charts["forecast_drift"] 是同一份文件的两种引用方式：
    # main 只把路径写进 charts（ready 时），drift.analyze 的返回值里也带一份。
    # 报告读 charts，但手工拼的 result.json 可能只有 drift.chart——
    # 两处都看，避免把已生成的图误报成"未生成"。
    chart_paths = dict(charts)
    if not chart_paths.get("forecast_drift") and drift.get("chart"):
        chart_paths["forecast_drift"] = drift["chart"]
    for key, path in chart_paths.items():
        if not path:
            continue
        w(f"- `{Path(path).name}` —— {names.get(key, key)}")
    missing = [k for k in names if not chart_paths.get(k)]
    if missing:
        w("")
        w(f"未生成：{'、'.join(names[k] for k in missing)}")
    w("")
    w(f"离线可打开：**{'是' if d.get('offline_ready') else '否'}**"
      + ("" if d.get("offline_ready") else "（依赖 CDN，断网白屏）"))
    w("")

    # ---- 六、数据质量 ----
    w("## 六、数据质量")
    w("")
    if cr.get("offline_replay"):
        w(f"> 本次为**离线重放**（只重出图，未联网）。{cr.get('note', '')}")
        w("")
    else:
        w(f"- 原始 {cr.get('raw', 0)} 条 → 有效 **{cr.get('clean', 0)}** 条")
        w(f"- 日期不可解析剔除：{cr.get('dropped_invalid_date', 0)}")
        w(f"- 温度越界置空：{cr.get('dropped_out_of_range', 0)}")
        w(f"- 缺失温度插值：{cr.get('filled_missing_temp', 0)}")
        w("")
    w(f"- 结果是否陈旧：**{'是' if d.get('stale') else '否'}**"
      f"（{d.get('stale_info', {}).get('note', '')}）")
    w("")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


if __name__ == "__main__":
    p = render_report()
    print(f"报告已写 {p}")

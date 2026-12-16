"""
[INPUT]: 依赖 pandas DataFrame 的 forecast 表
[OUTPUT]: 导出 build_advice(df) 返回逐日建议列表、summarize(advice) 返回整体出行结论
[POS]: topic1_weather 的业务规则层。规则是纯阈值模板，不引入模型；图表与报告都从这里取文案
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

# 规则表：(条件函数, 标签, 建议文案)。顺序即优先级，先命中先落。
_RULES = [
    (lambda r: any(k in (r.get("day_text") or "") for k in ("雪", "冰粒", "冻雨")),
     "雨雪", "有降雪，路面易结冰，建议穿防滑鞋并预留通勤时间"),
    (lambda r: any(k in (r.get("day_text") or "") for k in ("雨", "阵雨", "雷阵雨")),
     "降水", "有降水，携带雨具，骑行改为公共交通"),
    (lambda r: "霾" in (r.get("day_text") or ""),
     "霾", "有霾，敏感人群减少户外运动，外出佩戴口罩"),
    (lambda r: "雾" in ((r.get("day_text") or "") + (r.get("night_text") or "")),
     "雾", "有雾，能见度低，驾车减速并开雾灯"),
    (lambda r: (r.get("high_temp") or 0) - (r.get("low_temp") or 0) >= 10,
     "温差大", "昼夜温差超过 10℃，建议洋葱式穿衣，早晚加外套"),
    (lambda r: (r.get("high_temp") or 0) >= 30,
     "高温", "气温偏高，注意补水防晒，避开正午长时间户外"),
    (lambda r: (r.get("low_temp") or 0) <= -5,
     "严寒", "夜间低于 -5℃，注意防冻，车辆需换防冻液"),
    (lambda r: (r.get("low_temp") or 0) <= 0,
     "低温", "夜间跌破 0℃，注意保暖，谨防水管与车辆结冰"),
    (lambda r: "大风" in ((r.get("day_wind") or "") + (r.get("night_wind") or ""))
     or any(f"{n}级" in (r.get("day_wind") or "") for n in range(6, 10)),
     "大风", "风力较大，注意高空坠物，骑行注意侧风"),
]

_GOOD = ("晴", "多云")

# 各标签的扣分权重。同是"低温"，冬季天天零下，扣分过重会让七天全是低分、失去区分度；
# 真正影响出行的是降水、结冰、大风，因此权重按"对出行的实际阻碍"排序而非按危险程度。
_PENALTY = {
    "雨雪": 25, "降水": 15, "严寒": 20, "低温": 5, "高温": 15,
    "大风": 15, "霾": 12, "雾": 12, "温差大": 6,
}


def build_advice(df) -> list[dict]:
    """逐日生成建议。每条含 date/text/tags/score，score 用于整体结论加权。

    基准 92 而非 100：冬季郑州七天里五六天都是"多云无降水"，若基准取 100 再扣分，
    上限截断会把它们全部压成满分，看不出"阴天比晴天略差"。留 8 分头部空间后，
    晴/多云能顶到 95，阴天落在 87，降雪落到 60 出头。
    """
    out = []
    for row in df.to_dict("records"):
        tags, texts = [], []
        for cond, tag, tip in _RULES:
            if cond(row):
                tags.append(tag)
                texts.append(tip)
        if not tags:
            tags.append("适宜")
            texts.append("天气平稳，适宜出行与户外活动")
        score = 92
        if (row.get("day_text") or "") in _GOOD:
            score += 8
        score -= sum(_PENALTY.get(t, 10) for t in tags if t != "适宜")
        out.append({
            "date": row["forecast_date"],
            "day_text": row.get("day_text") or "-",
            "high": row.get("high_temp"),
            "low": row.get("low_temp"),
            "tags": tags,
            "advice": "；".join(texts),
            "score": max(0, min(100, score)),
        })
    return out


def summarize(advice: list[dict]) -> dict:
    """整体结论：最好的一天、最差的一天、是否需要带伞。"""
    if not advice:
        return {}
    best = max(advice, key=lambda x: x["score"])
    worst = min(advice, key=lambda x: x["score"])
    rain_days = [a["date"] for a in advice
                 if any(t in ("雨雪", "降水") for t in a["tags"])]
    return {
        "best_day": best,
        "worst_day": worst,
        "rain_days": rain_days,
        "avg_high": round(sum(a["high"] or 0 for a in advice) / len(advice), 1),
        "avg_low": round(sum(a["low"] or 0 for a in advice) / len(advice), 1),
    }

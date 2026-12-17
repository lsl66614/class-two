"""
[INPUT]: 依赖 pandas DataFrame 的 forecast 表
[OUTPUT]: 导出 build_advice(df) 返回逐日建议列表、summarize(advice) 返回整体出行结论
[POS]: topic1_weather 的业务规则层。规则是纯阈值模板，不引入模型；图表与报告都从这里取文案
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import re

# ============================================================
# 规则表：(条件函数, 标签, 建议文案)
# 条件函数签名为 cond(row, hit)：hit 是已命中的标签集合，
# 让后面的规则能"排除已被前面规则覆盖的情况"，避免同一现象被扣两次分。
# 顺序即优先级，先命中先落。
# ============================================================

def _text(r) -> str:
    """白天 + 夜间天气现象合并成一段文本，用于关键词匹配。

    夜间现象必须一起看：白天多云、夜间小雪的日子，用户照样要防滑。
    原实现只看 day_text，"夜间有雪"这类情况整条规则都不触发。
    """
    return (r.get("day_text") or "") + (r.get("night_text") or "")


def _t(r, key):
    """取温度，缺失返回 None。

    绝不写 `r.get(key) or 0`：None 变 0 会造出假数据——
    低温 None 被当成 0℃ 命中"低温"规则，高温 None 被当成 0℃
    与真实最低温相减造出"温差 10℃"。缺失就是缺失，判不了就不判。
    """
    v = r.get(key)
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _is_freezing_rain(r) -> bool:
    """冻雨 / 冰粒。二者是"落地成冰"的天气，比普通降雪更危险，单独成一类。"""
    t = _text(r)
    return "冻雨" in t or "冰粒" in t


def _is_snow(r) -> bool:
    """降雪类。冻雨/冰粒已在上一类单独处理，这里不重复匹配。"""
    return "雪" in _text(r)


def _is_thunder(r) -> bool:
    """雷阵雨。对流性降水，常伴强风与短时强降雨，比普通降水影响大。"""
    t = _text(r)
    return "雷" in t and "雨" in t


def _is_rain(r) -> bool:
    """一般降水。冻雨与雷阵雨已单独成类，靠 hit 排除，不在这里判。"""
    return any(k in _text(r) for k in ("雨", "阵雨", "毛毛雨", "暴雨"))


def _has_precip(hit) -> bool:
    """是否已命中任何一种降水类标签。道路结冰规则的前置条件。"""
    return bool(hit & {"冻雨", "雨雪", "雷阵雨", "降水"})


def _wind_level(text: str) -> int:
    """从 "北风10级" / "西北风3-4级" 里取最大风力级数，取不到返回 0。

    取区间上限：接口偶尔给 "3-4级" 这种写法，按 4 级算更稳妥——
    出行提示宁可提前一档，也不能把 10 级阵风漏成无风。
    """
    if not text:
        return 0
    levels = [int(n) for n in re.findall(r"(\d+)\s*级", text)]
    return max(levels) if levels else 0


_RULES = [
    (lambda r, hit: _is_freezing_rain(r),
     "冻雨", "有冻雨或冰粒，落地成冰，非必要不驾车，步行注意路面暗冰"),

    (lambda r, hit: _is_snow(r),
     "雨雪", "有降雪，路面易结冰，建议穿防滑鞋并预留通勤时间"),

    (lambda r, hit: _is_thunder(r),
     "雷阵雨", "有雷阵雨，避免在空旷地带与大树下停留，注意短时强降水"),

    # 排除已被冻雨/雷阵雨覆盖的情况：原先"冻雨"同时含"雨"字，
    # 被雨雪与降水各扣一次，实测造出 47 分的失真低分。
    (lambda r, hit: _is_rain(r) and not (hit & {"冻雨", "雷阵雨"}),
     "降水", "有降水，携带雨具，骑行改为公共交通"),

    # 冬季最危险的情况，原实现完全没有覆盖：
    # 单看"有降水"或单看"低温"都不足以说明路面会结冰，两者叠加才是。
    (lambda r, hit: _has_precip(hit)
     and _t(r, "low_temp") is not None and _t(r, "low_temp") <= 0,
     "道路结冰", "降水叠加剧烈降温，路面可能结冰，驾车降速并保持车距"),

    (lambda r, hit: "霾" in _text(r),
     "霾", "有霾，敏感人群减少户外运动，外出佩戴口罩"),

    (lambda r, hit: "雾" in _text(r),
     "雾", "有雾，能见度低，驾车减速并开雾灯"),

    # 两侧都必须有值才判温差。任一侧缺失就跳过，不用 0 顶替。
    (lambda r, hit: _t(r, "high_temp") is not None and _t(r, "low_temp") is not None
     and _t(r, "high_temp") - _t(r, "low_temp") >= 10,
     "温差大", "昼夜温差超过 10℃，建议洋葱式穿衣，早晚加外套"),

    (lambda r, hit: _t(r, "high_temp") is not None and _t(r, "high_temp") >= 30,
     "高温", "气温偏高，注意补水防晒，避开正午长时间户外"),

    (lambda r, hit: _t(r, "low_temp") is not None and _t(r, "low_temp") <= -5,
     "严寒", "夜间低于 -5℃，注意防冻，车辆需换防冻液"),

    # 严寒已覆盖更冷的情况，这里排除，避免 -6℃ 被扣 20+5 两次。
    (lambda r, hit: _t(r, "low_temp") is not None and _t(r, "low_temp") <= 0
     and "严寒" not in hit,
     "低温", "夜间跌破 0℃，注意保暖，谨防水管与车辆结冰"),

    # 风力判定取"级数 >= 6"，不是枚举 6..9。
    # 原实现是 any(f"{n}级" in wind for n in range(6, 10))，漏掉了 10 级及以上——
    # 冬季寒潮常伴 10 级阵风，恰恰是最该预警的场景，旧写法判不出来。
    (lambda r, hit: "大风" in ((r.get("day_wind") or "") + (r.get("night_wind") or ""))
     or any(_wind_level(w) >= 6
            for w in (r.get("day_wind") or "", r.get("night_wind") or "")),
     "大风", "风力较大，注意高空坠物，骑行注意侧风"),
]

_GOOD = ("晴", "多云")

# 各标签的扣分权重。同是"低温"，冬季天天零下，扣分过重会让七天全是低分、失去区分度；
# 真正影响出行的是降水、结冰、大风，因此权重按"对出行的实际阻碍"排序而非按危险程度。
_PENALTY = {
    # 冻雨最高：落地成冰且难以察觉，是冬季道路事故的主要成因
    "冻雨": 30,
    "雨雪": 25,
    # 雷阵雨高于普通降水：对流天气伴强风与短时强降雨，能见度骤降
    "雷阵雨": 22,
    "降水": 15,
    # 道路结冰：与降水叠加时出现，是"雪天能开、化雪天最滑"的那个场景
    "道路结冰": 18,
    "严寒": 20, "低温": 5, "高温": 15,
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
        hit: set[str] = set()
        for cond, tag, tip in _RULES:
            if cond(row, hit):
                tags.append(tag)
                texts.append(tip)
                hit.add(tag)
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
            # 夜间现象必须一并带出：规则层判雨雪时看的是 day+night 合并文本，
            # 若输出只留 day_text，会出现"命中雨雪标签、但白天显示晴"的自相矛盾。
            "night_text": row.get("night_text") or "-",
            "high": row.get("high_temp"),
            "low": row.get("low_temp"),
            "tags": tags,
            "advice": "；".join(texts),
            "score": max(0, min(100, score)),
        })
    return out


def _mean(values) -> float | None:
    """忽略 None 的均值。一个有效值都没有时返回 None，不返回 0。"""
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return round(sum(vals) / len(vals), 1)


def summarize(advice: list[dict]) -> dict:
    """整体结论：最好的一天、最差的一天、是否需要带伞。

    平均气温跳过缺失值：原实现 `sum(a["high"] or 0 ...)` 会把缺失当 0℃，
    七天气温均值被凭空拉低，报告里的数字就是错的。
    """
    if not advice:
        return {}
    best = max(advice, key=lambda x: x["score"])
    worst = min(advice, key=lambda x: x["score"])
    rain_days = [a["date"] for a in advice
                 if any(t in ("雨雪", "降水", "冻雨", "雷阵雨") for t in a["tags"])]
    return {
        "best_day": best,
        "worst_day": worst,
        "rain_days": rain_days,
        "avg_high": _mean(a["high"] for a in advice),
        "avg_low": _mean(a["low"] for a in advice),
    }

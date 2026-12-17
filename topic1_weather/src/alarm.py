"""
[INPUT]: 依赖 fetcher.fetch_now 返回的 alarm 数组；依赖 pandas DataFrame 的 forecast 表做日期匹配
[OUTPUT]: 导出 parse_alarms(raw)、match_days(alarms, df)、apply(alarms, df, advice)、summarize(alarms, by_date)
[POS]: topic1_weather 的官方预警层。规则层回答"按阈值该注意什么"，本层回答"气象台已经发布了什么"。
       两者对齐后，result.json 里同时存在自算建议与官方口径；本层不改规则层的判定，只补官方信息。
       两源口径打架时（官方说暴雪、预报无降水）显式标记 conflict，不静默丢弃
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import re

# ============================================================
# 预警类型 → 天气现象关键词
# 只放"靠天气现象就能匹配"的类型；寒潮/大风/高温/道路结冰要判数值，单独处理
# ============================================================
_TYPE_KEYWORDS = {
    "暴雪": ("雪",),
    "暴雨": ("雨",),
    "雷电": ("雷",),
    "大雾": ("雾",),
    "霾": ("霾",),
    "沙尘暴": ("沙", "尘"),
}

# 预警类型 → 规则层已有的同义标签。
# 命中说明规则层已经按阈值判过这件事，本层只补文案、不再扣分，避免同一现象被扣两次。
_TYPE_TO_RULE_TAG = {
    "暴雪": "雨雪",
    "道路结冰": "道路结冰",
    "暴雨": "降水",
    "雷电": "雷阵雨",
    "大雾": "雾",
    "霾": "霾",
    "大风": "大风",
    "寒潮": "严寒",
}

# 级别 → 补扣权重。只在该现象未被规则层覆盖时生效。
# 这套权重与 advice._PENALTY 不同口径：advice 按"对出行的实际阻碍"排序，
# 这里按官方预警级别的严重度。两套并存是刻意的，不要合并。
_SEVERITY_PENALTY = {"RED": 25, "ORANGE": 18, "YELLOW": 12, "BLUE": 8}

_TYPE_ADVICE = {
    "暴雪": "减少非必要出行，注意屋顶与树枝积雪",
    "道路结冰": "非必要不驾车，步行避开结冰路面",
    "暴雨": "避免低洼地带与地下空间",
    "雷电": "远离空旷地带与高大树木",
    "大雾": "驾车开雾灯并降速",
    "霾": "减少户外运动，外出戴口罩",
    "大风": "注意高空坠物，远离广告牌与临时搭建物",
    "寒潮": "做好防寒防冻，注意水管与车辆",
    "高温": "避开正午户外，及时补水",
}

_LEVEL_TO_SEVERITY = {"蓝色": "BLUE", "黄色": "YELLOW",
                      "橙色": "ORANGE", "红色": "RED"}


def parse_alarms(raw) -> list[dict]:
    """把接口的 alarm 数组规整成可直接展示的结构。

    接口字段：id / title / signaltype / signallevel / effective / eventType / severity。
    severity 是英文大写（BLUE/YELLOW/ORANGE/RED），signallevel 是中文（蓝色/黄色/…）。
    两者都保留：判分用英文，展示用中文。缺失时互推，都缺就留空，不猜级别。
    """
    out = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        title = (item.get("title") or "").strip()
        stype = (item.get("signaltype") or "").strip()
        if not title and not stype:
            continue
        level = (item.get("signallevel") or "").strip()
        severity = (item.get("severity") or "").strip().upper()
        if not severity:
            severity = _LEVEL_TO_SEVERITY.get(level, "")
        out.append({
            "id": item.get("id") or "",
            "title": title,
            "type": stype,
            "level": level,
            "severity": severity,
            "effective": item.get("effective") or "",
            "event_type": item.get("eventType") or "",
            "advice": _TYPE_ADVICE.get(stype, "关注官方预警信息"),
        })
    return out


def _row_matches(alarm: dict, row: dict) -> bool:
    """这条预警是否适用于预报里的这一行。

    数值类预警（寒潮/大风/高温/道路结冰）判字段，其余按天气现象关键词匹配。
    """
    t = alarm.get("type") or ""
    text = (row.get("day_text") or "") + (row.get("night_text") or "")
    low = row.get("low_temp")
    high = row.get("high_temp")

    if t == "道路结冰":
        precip = any(k in text for k in ("雪", "雨", "冻雨", "冰粒"))
        return precip and low is not None and low <= 0
    if t == "寒潮":
        return low is not None and low <= 0
    if t == "高温":
        return high is not None and high >= 35
    if t == "大风":
        wind = (row.get("day_wind") or "") + (row.get("night_wind") or "")
        return any(int(n) >= 6 for n in re.findall(r"(\d+)级", wind))

    kws = _TYPE_KEYWORDS.get(t)
    if not kws:
        return False
    return any(k in text for k in kws)


def match_days(alarms, df) -> dict[str, list[dict]]:
    """把每条预警挂到预报里适用的日期上，返回 {日期: [预警]}。

    为什么不按 effective 日期挂：
    effective 是"预警发布时间"，不是"影响日期"。12-17 上午发布的暴雪预警，
    影响的是 12-18 的预报。拿发布时间对日期会把预警挂错天。
    因此改为按天气现象与数值条件匹配；匹配不到任何日期的预警不硬塞，
    它仍然出现在 result.json 的 alarms 整体清单里。
    """
    if not alarms or df is None or df.empty:
        return {}
    by_date: dict[str, list[dict]] = {}
    for row in df.to_dict("records"):
        for a in alarms:
            if _row_matches(a, row):
                by_date.setdefault(row["forecast_date"], []).append(a)
    return by_date


def apply(alarms, df, advice: list[dict]) -> tuple[list[dict], dict]:
    """把官方预警并入逐日建议，返回 (改后的建议列表, 预警汇总)。

    并入规则：
      1. 该现象规则层已判出（_TYPE_TO_RULE_TAG 命中）→ 只加标签与文案，不扣分；
      2. 规则层漏判 → 按预警级别补扣，并打上 "预警:<类型>" 标签；
      3. 同一天多条预警各扣一次，多条预警叠加确实更危险，不做上限收敛。
    """
    by_date = match_days(alarms, df)
    for item in advice:
        for a in by_date.get(item["date"], []):
            tag = f"预警:{a['type']}"
            if tag in item["tags"]:
                continue
            item["tags"].append(tag)
            prefix = f"【{a['title']}】{a['advice']}"
            item["advice"] = prefix + ("；" + item["advice"] if item["advice"] else "")
            same = _TYPE_TO_RULE_TAG.get(a["type"])
            if same and same in item["tags"]:
                continue
            item["score"] = max(0, item["score"] - _SEVERITY_PENALTY.get(a["severity"], 8))
    return advice, summarize(alarms, by_date)


def summarize(alarms, by_date: dict | None = None) -> dict:
    """预警整体结论：按级别排序，给出最高级别、命中天数、以及未落地的预警。

    unmatched 是刻意保留的字段，不是遗漏：
    预警是"当前生效"的，预报是"未来 7 天"的，两者时间口径不同。
    实测出现过气象台 18:25 发暴雪+道路结冰预警，而 7 天预报里一条降水都没有——
    此时预警挂不到任何预报日。这不是匹配算法失败，是两种数据源本身在打架。
    把它显式列出来，让用户看到"官方说暴雪，我的规则算不出雪"，
    比悄悄丢弃、只显示"适宜出行"安全得多。
    """
    if not alarms:
        return {"n": 0, "alarms": [], "n_matched_days": 0, "n_matches": 0,
                "unmatched": [], "conflict": False, "headline": "当前无官方预警"}
    order = {"RED": 0, "ORANGE": 1, "YELLOW": 2, "BLUE": 3}
    ranked = sorted(alarms, key=lambda a: order.get(a.get("severity") or "", 4))
    top = ranked[0]
    by_date = by_date or {}

    matched_ids = {a.get("id") or a.get("title")
                   for group in by_date.values() for a in group}
    unmatched = [a for a in ranked
                 if (a.get("id") or a.get("title")) not in matched_ids]
    # 冲突的判据：有预警生效，但没有任何一条能落到预报日上
    conflict = bool(unmatched) and not by_date

    level = top.get("level") or top.get("severity") or "未知级别"
    parts = [f"{len(alarms)} 条官方预警，最高 {level}：{top.get('type') or top.get('title')}"]
    if by_date:
        parts.append(f"覆盖 {len(by_date)} 个预报日")
    if conflict:
        parts.append("未来 7 天预报未体现该天气，官方与规则口径不一致，请以官方预警为准")

    return {
        "n": len(alarms),
        "alarms": ranked,
        "n_matched_days": len(by_date),
        "n_matches": sum(len(v) for v in by_date.values()),
        "unmatched": unmatched,
        "conflict": conflict,
        "headline": "；".join(parts),
    }

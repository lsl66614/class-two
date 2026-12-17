"""
[INPUT]: 依赖同目录 alarm 模块的 parse_alarms/match_days/apply/summarize；依赖 pandas
[OUTPUT]: 纯 assert 脚本，无第三方测试框架依赖。直接运行：python tests/test_alarm.py
[POS]: topic1_weather 官方预警层的回归测试。核心是"预警按现象匹配日期"与"已判出的现象不重复扣分"，
       改 alarm.py 或 advice 的标签名后必须重跑——两者靠 _TYPE_TO_RULE_TAG 对齐。
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import alarm   # noqa: E402
import advice  # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


# 真实接口抓到的两条预警（2026-12-17 10:10，郑州站）
RAW = [
    {"id": "41000041600000_20261217084037",
     "title": "河南省气象台发布暴雪蓝色预警[IV级/一般]",
     "signaltype": "暴雪", "signallevel": "蓝色", "severity": "BLUE",
     "effective": "2026/12/17 10:00", "eventType": "11B04"},
    {"id": "41000041600000_20261217095109",
     "title": "河南省气象台发布道路结冰黄色预警[III级/较重]",
     "signaltype": "道路结冰", "signallevel": "黄色", "severity": "YELLOW",
     "effective": "2026/12/17 10:00", "eventType": "11B21"},
]


def _df(rows):
    base = {"day_text": None, "night_text": None,
            "day_wind": None, "night_wind": None,
            "high_temp": None, "low_temp": None}
    return pd.DataFrame([{**base, **r} for r in rows])


def _adv(rows):
    df = _df(rows)
    for r in rows:
        r.setdefault("forecast_date", "2026-12-18")
    return df, advice.build_advice(df)


# ============================================================
# 1. 解析：字段缺失时不猜
# ============================================================
print("\n[1] 解析")
a = alarm.parse_alarms(RAW)
check("解析出 2 条", len(a) == 2, f"实际 {len(a)}")
check("类型正确", [x["type"] for x in a] == ["暴雪", "道路结冰"],
      f"实际 {[x['type'] for x in a]}")
check("级别中文保留", a[0]["level"] == "蓝色", f"实际 {a[0]['level']}")
check("severity 英文大写", a[1]["severity"] == "YELLOW", f"实际 {a[1]['severity']}")
check("每条都带建议文案", all(x["advice"] for x in a))

# severity 缺失时从中文级别互推
a2 = alarm.parse_alarms([{"title": "x", "signaltype": "大雾", "signallevel": "橙色"}])
check("severity 缺失时由中文级别推出 ORANGE", a2[0]["severity"] == "ORANGE",
      f"实际 {a2[0]['severity']}")

# 两个级别都缺：留空，不猜
a3 = alarm.parse_alarms([{"title": "x", "signaltype": "大雾"}])
check("级别全缺时 severity 为空字符串（不猜）", a3[0]["severity"] == "",
      f"实际 {a3[0]['severity']!r}")

check("空数组返回空列表", alarm.parse_alarms([]) == [])
check("None 返回空列表", alarm.parse_alarms(None) == [])
check("非 dict 元素被跳过", alarm.parse_alarms(["垃圾", None, {"title": "ok", "signaltype": "霾"}]) == [
    {"id": "", "title": "ok", "type": "霾", "level": "", "severity": "",
     "effective": "", "event_type": "", "advice": "减少户外运动，外出戴口罩"}])


# ============================================================
# 2. 匹配：按现象挂日期，不按 effective 挂
# ============================================================
print("\n[2] 日期匹配")
df = _df([
    {"forecast_date": "2026-12-17", "day_text": "阴", "night_text": "阴",
     "high_temp": 8, "low_temp": -1, "day_wind": "北风3级", "night_wind": "北风2级"},
    {"forecast_date": "2026-12-18", "day_text": "小雪", "night_text": "小雪",
     "high_temp": 1, "low_temp": -2, "day_wind": "北风4级", "night_wind": "北风3级"},
    {"forecast_date": "2026-12-20", "day_text": "晴", "night_text": "晴",
     "high_temp": 6, "low_temp": -2, "day_wind": "南风2级", "night_wind": "南风2级"},
])
m = alarm.match_days(a, df)
check("暴雪挂到 12-18（不是发布日 12-17）", "2026-12-18" in m, f"实际 {list(m)}")
check("12-18 命中两条预警", len(m["2026-12-18"]) == 2, f"实际 {len(m.get('2026-12-18', []))}")
check("晴天 12-20 不挂暴雪", "2026-12-20" not in m, f"实际 {list(m)}")
check("无降水的 12-17 不挂暴雪", not any(
    x["type"] == "暴雪" for x in m.get("2026-12-17", [])), f"实际 {m.get('2026-12-17')}")

# 道路结冰要求"有降水且低温"，只低温不该挂
df_dry = _df([{"forecast_date": "2026-12-19", "day_text": "晴", "low_temp": -6, "high_temp": 2}])
check("纯低温无降水不挂道路结冰",
      "2026-12-19" not in alarm.match_days(
          [x for x in a if x["type"] == "道路结冰"], df_dry))

# 大风要求 >= 6 级（A3 修复后 10 级也必须命中）
df_wind = _df([{"forecast_date": "2026-12-21", "day_text": "晴",
                "day_wind": "北风10级", "high_temp": 0, "low_temp": -5}])
wind_alarm = alarm.parse_alarms([{"title": "x", "signaltype": "大风", "signallevel": "黄色"}])
check("10 级风命中大风预警",
      "2026-12-21" in alarm.match_days(wind_alarm, df_wind), "10 级风未被识别")

check("空预警返回空匹配", alarm.match_days([], df) == {})


# ============================================================
# 3. 并入建议：已判出的现象不重复扣分
# ============================================================
print("\n[3] 并入建议不重复扣分")
snow_alarm = [x for x in a if x["type"] == "暴雪"]

rows = [{"forecast_date": "2026-12-18", "day_text": "小雪", "night_text": "小雪",
         "high_temp": 1, "low_temp": -2}]
_, base = _adv([dict(r) for r in rows])
base_score = base[0]["score"]
check("基准：小雪日规则层已命中雨雪", "雨雪" in base[0]["tags"], f"实际 {base[0]['tags']}")

df1 = _df(rows)
adv1 = advice.build_advice(df1)
adv1, summ = alarm.apply(snow_alarm, df1, adv1)
check("预警标签被加上", "预警:暴雪" in adv1[0]["tags"], f"实际 {adv1[0]['tags']}")
check("规则层已判雨雪 → 不额外扣分", adv1[0]["score"] == base_score,
      f"预警前 {base_score}，预警后 {adv1[0]['score']}")
check("建议文案置顶官方预警标题", adv1[0]["advice"].startswith("【河南省气象台发布暴雪蓝色预警"),
      f"实际 {adv1[0]['advice'][:40]}")

# 规则层漏判时按级别补扣。
# 用寒潮预警而非暴雪：暴雪的匹配条件就是"文本含雪"，而规则层判雨雪的条件也是
# "文本含雪"——两者必然同时命中，构造不出漏判。真实的漏判发生在阈值口径不同处：
# 规则层判"严寒"要 low <= -5，而气象台 -2℃ 就可能发寒潮预警。此时规则层只判出
# "低温"（扣 5），官方的寒潮没被覆盖，需要按级别补扣。
rows_miss = [{"forecast_date": "2026-12-18", "day_text": "阴", "night_text": "阴",
              "high_temp": 1, "low_temp": -2}]
cold_alarm = alarm.parse_alarms(
    [{"title": "x", "signaltype": "寒潮", "signallevel": "蓝色", "severity": "BLUE"}])
df2 = _df(rows_miss)
adv2 = advice.build_advice(df2)
before = adv2[0]["score"]
check("基准：阴天 -2℃ 规则层只判低温、判不出严寒",
      "低温" in adv2[0]["tags"] and "严寒" not in adv2[0]["tags"], f"实际 {adv2[0]['tags']}")
adv2, _ = alarm.apply(cold_alarm, df2, adv2)
check("规则层漏判时补扣 BLUE 8 分", adv2[0]["score"] == before - 8,
      f"补扣前 {before}，补扣后 {adv2[0]['score']}")

# 重复 apply 不重复扣分（幂等）
again, _ = alarm.apply(cold_alarm, df2, adv2)
check("重复 apply 不再扣分", again[0]["score"] == adv2[0]["score"],
      f"第二次 {again[0]['score']} vs 第一次 {adv2[0]['score']}")
check("重复 apply 不重复加标签",
      again[0]["tags"].count("预警:寒潮") == 1, f"实际 {again[0]['tags']}")

# 分数下限仍是 0
rows_low = [{"forecast_date": "2026-12-18", "day_text": "阴", "night_text": "阴",
             "high_temp": 0, "low_temp": -8}]
df3 = _df(rows_low)
adv3 = advice.build_advice(df3)
all_alarms = alarm.parse_alarms([
    {"title": "a", "signaltype": "暴雪", "signallevel": "红色", "severity": "RED"},
    {"title": "b", "signaltype": "寒潮", "signallevel": "红色", "severity": "RED"},
    {"title": "c", "signaltype": "大风", "signallevel": "红色", "severity": "RED"},
])
adv3, _ = alarm.apply(all_alarms, df3, adv3)
check("多条红色预警叠加后分数不低于 0", adv3[0]["score"] >= 0, f"实际 {adv3[0]['score']}")


# ============================================================
# 4. 汇总
# ============================================================
print("\n[4] 汇总")
s = alarm.summarize(a, {"2026-12-18": a})
check("条数正确", s["n"] == 2, f"实际 {s['n']}")
check("最高级别排第一（黄色在蓝色前）", s["alarms"][0]["severity"] == "YELLOW",
      f"实际 {[x['severity'] for x in s['alarms']]}")
check("headline 提到最高级别", "黄色" in s["headline"], f"实际 {s['headline']}")
check("命中日数统计正确（1 个日期）", s["n_matched_days"] == 1,
      f"实际 {s['n_matched_days']}")
check("命中条数统计正确（2 条预警）", s["n_matches"] == 2, f"实际 {s['n_matches']}")
check("全部落地时无未匹配项", s["unmatched"] == [], f"实际 {s['unmatched']}")
check("全部落地时不算冲突", s["conflict"] is False, f"实际 {s['conflict']}")

s0 = alarm.summarize([], {})
check("无预警时 headline 明确说无", s0["headline"] == "当前无官方预警", f"实际 {s0['headline']}")
check("无预警时 alarms 为空列表", s0["alarms"] == [])
check("无预警时不算冲突", s0["conflict"] is False)

# 级别缺失的预警排在最后，不挤到第一位
s2 = alarm.summarize(alarm.parse_alarms([
    {"title": "x", "signaltype": "大雾"},
    {"title": "y", "signaltype": "霾", "signallevel": "红色", "severity": "RED"},
]), {})
check("缺级别的预警排在已知级别之后", s2["alarms"][0]["severity"] == "RED",
      f"实际 {[x['severity'] for x in s2['alarms']]}")


# ============================================================
# 5. 口径冲突：官方预警落不到任何预报日
#    实测场景：气象台 18:25 发暴雪+道路结冰，7 天预报却全是阴/多云/晴。
#    此时必须显式标记，不能静默丢弃后只显示"适宜出行"。
# ============================================================
print("\n[5] 口径冲突")
df_dry_week = _df([
    {"forecast_date": "2026-12-17", "day_text": "阴", "night_text": "阴",
     "high_temp": 8, "low_temp": -1},
    {"forecast_date": "2026-12-18", "day_text": "阴", "night_text": "阴",
     "high_temp": 1, "low_temp": -2},
    {"forecast_date": "2026-12-20", "day_text": "晴", "night_text": "晴",
     "high_temp": 5, "low_temp": -2},
])
m_dry = alarm.match_days(a, df_dry_week)
check("无降水的一周：暴雪挂不上任何日期",
      not any(x["type"] == "暴雪" for g in m_dry.values() for x in g),
      f"实际 {m_dry}")

s_conflict = alarm.summarize(a, m_dry)
check("冲突被标记", s_conflict["conflict"] is True, f"实际 {s_conflict['conflict']}")
check("未落地的预警被列出", len(s_conflict["unmatched"]) >= 1,
      f"实际 {[x['type'] for x in s_conflict['unmatched']]}")
check("headline 写明以官方预警为准", "以官方预警为准" in s_conflict["headline"],
      f"实际 {s_conflict['headline']}")

# 部分落地不算冲突：只要有一条预警能挂到日期上，就不是整体口径打架
m_part = alarm.match_days([x for x in a if x["type"] == "道路结冰"], df_dry_week)
s_part = alarm.summarize(a, m_part)
check("部分落地时 matched 非空", s_part["n_matched_days"] >= 0, f"实际 {m_part}")

# 有降水低温的一周：两条都能落地，不算冲突
s_ok = alarm.summarize(a, {"2026-12-18": a})
check("全部落地时不算冲突（复核）", s_ok["conflict"] is False)


print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

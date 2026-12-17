"""
[INPUT]: 依赖同目录 advice 模块的 build_advice/summarize；依赖 pandas
[OUTPUT]: 纯 assert 脚本，无第三方测试框架依赖。直接运行：python tests/test_advice.py
[POS]: topic1_weather 的规则层回归测试。每条用例对应一个曾经出过错或特别危险的场景，
       改 advice.py 后必须重跑——规则是纯函数，这里的断言就是它的规格说明。
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import advice  # noqa: E402


def _df(rows: list[dict]) -> pd.DataFrame:
    """构造最小 forecast 表。只给规则用得到的列。"""
    base = {"day_text": None, "night_text": None,
            "day_wind": None, "night_wind": None}
    return pd.DataFrame([{**base, **r} for r in rows])


def _one(**kw) -> dict:
    """单日建议。"""
    kw.setdefault("forecast_date", "2026-12-18")
    return advice.build_advice(_df([kw]))[0]


PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


# ============================================================
# 1. 正常天气：晴天满分，不该命中任何警告
# ============================================================
print("\n[1] 正常天气")
a = _one(day_text="晴", high_temp=16, low_temp=9)      # 温差 7，不触发温差大
check("晴天无警告标签", a["tags"] == ["适宜"], f"实际 {a['tags']}")
check("晴天满分 100", a["score"] == 100, f"实际 {a['score']}")

a = _one(day_text="多云", high_temp=15, low_temp=8)
check("多云也不扣分", a["tags"] == ["适宜"], f"实际 {a['tags']}")

a = _one(day_text="阴", high_temp=15, low_temp=8)
check("阴天落 92 分（低于晴天的 100，仍有区分度）", a["score"] == 92, f"实际 {a['score']}")


# ============================================================
# 2. 冻雨：曾经被"雨雪"和"降水"各扣一次，实测造出 47 分
# ============================================================
print("\n[2] 冻雨不再双算")
a = _one(day_text="冻雨", high_temp=0, low_temp=-3)
check("冻雨只命中冻雨一类", "冻雨" in a["tags"], f"实际 {a['tags']}")
check("不再同时命中降水", "降水" not in a["tags"], f"实际 {a['tags']}")
check("不再同时命中雨雪", "雨雪" not in a["tags"], f"实际 {a['tags']}")
# 92 - 30(冻雨) - 18(道路结冰) - 5(低温) = 39
# 旧逻辑是 92 - 25(雨雪) - 15(降水) - 5(低温) = 47：同一场冻雨被算了两遍降水类
check("冻雨得分 39（旧逻辑重复扣分只得 47，且漏了结冰）", a["score"] == 39, f"实际 {a['score']}")
check("冻雨一定判道路结冰（低温≤0）", "道路结冰" in a["tags"], f"实际 {a['tags']}")


# ============================================================
# 3. 雷阵雨权重高于普通降水
# ============================================================
print("\n[3] 雷阵雨单独提高权重")
thunder = _one(day_text="雷阵雨", high_temp=28, low_temp=20)
rain = _one(day_text="小雨", high_temp=28, low_temp=20)
check("雷阵雨命中雷阵雨标签", "雷阵雨" in thunder["tags"], f"实际 {thunder['tags']}")
check("雷阵雨不重复命中降水", "降水" not in thunder["tags"], f"实际 {thunder['tags']}")
check(f"雷阵雨({thunder['score']}) 低于普通降水({rain['score']})",
      thunder["score"] < rain["score"],
      f"雷阵雨 {thunder['score']} vs 降水 {rain['score']}")


# ============================================================
# 4. None 温度不再造假
# ============================================================
print("\n[4] None 温度不造假")
a = _one(day_text="多云", high_temp=None, low_temp=-3)
check("低温 None 时不判温差大", "温差大" not in a["tags"], f"实际 {a['tags']}")

a = _one(day_text="多云", high_temp=8, low_temp=None)
check("最低温 None 时不判温差大", "温差大" not in a["tags"], f"实际 {a['tags']}")
check("最低温 None 时不判低温", "低温" not in a["tags"], f"实际 {a['tags']}")

a = _one(day_text="多云", high_temp=None, low_temp=None)
check("两侧都 None 时只有适宜", a["tags"] == ["适宜"], f"实际 {a['tags']}")

s = advice.summarize([{"date": "d1", "high": None, "low": None, "tags": ["适宜"],
                       "score": 100, "day_text": "晴"}])
check("全缺失时 avg_high 为 None 而不是 0", s["avg_high"] is None, f"实际 {s['avg_high']}")

s = advice.summarize([
    {"date": "d1", "high": 10, "low": 0, "tags": ["适宜"], "score": 100, "day_text": "晴"},
    {"date": "d2", "high": None, "low": None, "tags": ["适宜"], "score": 90, "day_text": "晴"},
])
check("部分缺失时均值跳过 None（10，不是 5）", s["avg_high"] == 10.0, f"实际 {s['avg_high']}")


# ============================================================
# 5. 道路结冰：冬季最危险的情况，原实现完全没覆盖
# ============================================================
print("\n[5] 道路结冰组合")
a = _one(day_text="雨夹雪", high_temp=1, low_temp=-2)
check("有降水 + 低温 → 道路结冰", "道路结冰" in a["tags"], f"实际 {a['tags']}")
check("雨夹雪同时命中雨雪", "雨雪" in a["tags"], f"实际 {a['tags']}")

a = _one(day_text="小雪", high_temp=1, low_temp=-2)
check("纯降雪 + 低温 → 道路结冰", "道路结冰" in a["tags"], f"实际 {a['tags']}")

a = _one(day_text="小雨", high_temp=12, low_temp=5)
check("有降水但温度高 → 不判结冰", "道路结冰" not in a["tags"], f"实际 {a['tags']}")

a = _one(day_text="晴", high_temp=2, low_temp=-6)
check("低温但无降水 → 不判结冰", "道路结冰" not in a["tags"], f"实际 {a['tags']}")
check("无降水低温 -6 → 命中严寒", "严寒" in a["tags"], f"实际 {a['tags']}")
check("严寒时不再叠加低温（避免 -6 被扣两次）", "低温" not in a["tags"], f"实际 {a['tags']}")


# ============================================================
# 6. 夜间现象也要参与判断
# ============================================================
print("\n[6] 夜间天气现象参与规则")
a = _one(day_text="多云", night_text="小雪", high_temp=3, low_temp=-1)
check("白天多云、夜间小雪 → 命中雨雪", "雨雪" in a["tags"], f"实际 {a['tags']}")


# ============================================================
# 7. 大风：10 级及以上曾经漏判（range(6, 10) 只到 9）
# ============================================================
print("\n[7] 大风级数边界")
for level, want in ((5, False), (6, True), (9, True), (10, True), (11, True), (12, True)):
    a = _one(day_text="晴", high_temp=10, low_temp=2, day_wind=f"北风{level}级")
    check(f"{level} 级风 {'命中' if want else '不命中'}大风",
          ("大风" in a["tags"]) == want, f"实际 {a['tags']}")

a = _one(day_text="晴", high_temp=10, low_temp=2, night_wind="西北风10级")
check("夜间 10 级风同样命中", "大风" in a["tags"], f"实际 {a['tags']}")

a = _one(day_text="晴", high_temp=10, low_temp=2, day_wind="北风3-4级")
check("3-4 级区间取上限 4，不命中大风", "大风" not in a["tags"], f"实际 {a['tags']}")


# ============================================================
# 8. 打分边界
# ============================================================print("\n[7] 打分边界")
a = _one(day_text="晴", high_temp=38, low_temp=2)
check("高温 + 温差大 叠加后仍在 0-100 内", 0 <= a["score"] <= 100, f"实际 {a['score']}")

adv = advice.build_advice(_df([
    {"forecast_date": "2026-12-18", "day_text": "晴", "high_temp": 15, "low_temp": 8},
    {"forecast_date": "2026-12-19", "day_text": "冻雨", "high_temp": 0, "low_temp": -3},
]))
s = advice.summarize(adv)
check("summarize 选出最低分日为冻雨日", s["worst_day"]["date"] == "2026-12-19",
      f"实际 {s['worst_day']['date']}")
check("冻雨日计入需带伞", "2026-12-19" in s["rain_days"], f"实际 {s['rain_days']}")


print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

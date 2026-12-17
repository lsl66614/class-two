"""
[INPUT]: 依赖同目录 report.render_report；依赖临时目录构造 result.json 样本
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_report.py
[POS]: 课题一报告层的回归测试。核心是"每个数字必须能指回 result.json"：
       报告不重算、不补推测，缺字段时留空而不是编一个值。
       另外锁定两条曾出错的格式：夜间列必须有值、headline 不得重复拼接。
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config   # noqa: E402
import report   # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


_tmp = Path(tempfile.mkdtemp())
config.OUTPUT_DIR = _tmp

_DAY = {"date": "2026-12-18", "day_text": "阴", "night_text": "小雪",
        "high": 1.0, "low": -2.0, "tags": ["雨雪", "道路结冰"],
        "advice": "有降雪，路面易结冰", "score": 44}
_GOOD = {"date": "2026-12-20", "day_text": "晴", "night_text": "晴",
         "high": 6.0, "low": -2.0, "tags": ["低温"],
         "advice": "夜间跌破 0℃", "score": 95}


def _write(d, name="result.json"):
    p = _tmp / name
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return p


def _base(**over):
    d = {
        "city": "郑州", "generated_at": "2026-12-17 18:50:00",
        "offline_replay": False,
        "clean_report": {"raw": 7, "clean": 7, "dropped_invalid_date": 0,
                         "dropped_out_of_range": 0, "filled_missing_temp": 0},
        "offline_ready": True, "stale": False,
        "stale_info": {"note": "数据新鲜"},
        "alarms": {"n": 0, "alarms": [], "n_matched_days": 0, "n_matches": 0,
                   "unmatched": [], "conflict": False, "headline": "当前无官方预警"},
        "advice": [_DAY, _GOOD],
        "summary": {"best_day": _GOOD, "worst_day": _DAY,
                    "rain_days": ["2026-12-18"], "avg_high": 3.5, "avg_low": -2.0},
        "drift": {"ready": False, "reason": "只有 1 个采集日",
                  "fetch_days": ["2026-12-17"], "fetch_slots": ["2026-12-17 18:41"],
                  "sources": {"live": 1, "demo": 0, "demo_slots": [], "has_demo": False},
                  "n_targets": 0, "n_changed": 0, "summary": {},
                  "changed_targets": [], "weather_changes": [], "chart": None},
        "charts": {"temp_trend": str(_tmp / "temp_trend.html"),
                   "weather_pie": str(_tmp / "weather_pie.html"),
                   "advice_bar": str(_tmp / "advice_bar.html")},
    }
    d.update(over)
    return d


# ============================================================
# 1. 基础渲染
# ============================================================
print("\n[1] 基础渲染")
p = _write(_base())
out = report.render_report(p, _tmp / "report.md")
text = out.read_text(encoding="utf-8")

check("报告文件已生成", out.exists())
check("标题含城市", "郑州" in text)
check("含六个章节",
      all(h in text for h in ("## 一、官方预警", "## 二、出行结论", "## 三、逐日建议",
                              "## 四、预报漂移", "## 五、图表", "## 六、数据质量")),
      "章节缺失")
check("无预警时明说", "当前无官方预警" in text, f"实际片段 {text[text.find('## 一'):][:120]!r}")

# 夜间列必须有值：曾经只输出 day_text，报告里夜间整列是 "-"
check("逐日表含夜间现象", "| 小雪 |" in text, "夜间现象没进表")
check("逐日表含白天现象", "| 阴 |" in text, "白天现象没进表")
check("夜间与白天不同时能分辨",
      "| 2026-12-18 | 阴 | 小雪 |" in text, "白天/夜间两列没分开")

check("最适宜日正确", "2026-12-20" in text)
check("最不利日正确", "2026-12-18" in text)
check("评分分档：95 为优", "评分 **95**（优）" in text)
check("评分分档：44 为差", "评分 **44**（差）" in text)
check("需带伞日期列出", "2026-12-18" in text)
check("三张图都列出", all(n in text for n in
                        ("temp_trend.html", "weather_pie.html", "advice_bar.html")))
check("未生成的漂移图标明", "未生成" in text, "漂移图缺失时未说明")
check("离线状态写明", "离线可打开：**是**" in text)


# ============================================================
# 2. 预警：headline 不重复拼接
# ============================================================
print("\n[2] 预警段落")
alarm_head = "2 条官方预警，最高 黄色：道路结冰"
d = _base(alarms={
    "n": 2, "n_matched_days": 0, "n_matches": 0, "conflict": True,
    "headline": alarm_head + "；未来 7 天预报未体现该天气",
    "alarms": [
        {"type": "道路结冰", "level": "黄色", "severity": "YELLOW",
         "title": "河南省气象台发布道路结冰黄色预警", "effective": "2026/12/17 10:00",
         "advice": "非必要不驾车"},
        {"type": "暴雪", "level": "蓝色", "severity": "BLUE",
         "title": "河南省气象台发布暴雪蓝色预警", "effective": "2026/12/17 10:00",
         "advice": "减少出行"},
    ],
    "unmatched": [],
})
p = _write(d, "r2.json")
text = report.render_report(p, _tmp / "r2.md").read_text(encoding="utf-8")

check("headline 只出现一次（不重复拼条数）",
      text.count("2 条官方预警，最高 黄色") == 1,
      f"出现 {text.count('2 条官方预警，最高 黄色')} 次")
check("两条预警都进表", "道路结冰" in text and "暴雪" in text)
check("冲突时给出以官方为准的提示", "出行请以官方预警为准" in text, "缺少冲突提示")
check("预警表含生效时间", "2026/12/17 10:00" in text)

# 部分未匹配（非整体冲突）时，列出未匹配的
d = _base(alarms={
    "n": 2, "n_matched_days": 1, "n_matches": 1, "conflict": False,
    "headline": "2 条官方预警，最高 蓝色：暴雪；覆盖 1 个预报日",
    "alarms": [
        {"type": "暴雪", "level": "蓝色", "severity": "BLUE", "title": "暴雪预警",
         "effective": "2026/12/17 10:00", "advice": "x"},
        {"type": "大雾", "level": "黄色", "severity": "YELLOW", "title": "大雾预警",
         "effective": "2026/12/17 10:00", "advice": "y"},
    ],
    "unmatched": [{"type": "大雾", "level": "黄色", "severity": "YELLOW",
                   "title": "大雾预警", "advice": "y"}],
})
p = _write(d, "r3.json")
text = report.render_report(p, _tmp / "r3.md").read_text(encoding="utf-8")
check("非整体冲突时不打冲突横幅", "出行请以官方预警为准" not in text)
check("列出未匹配的预警", "未匹配到具体预报日" in text, "未列出未匹配项")
check("未匹配项含类型与级别", "大雾(黄色)" in text, f"实际 {text[text.find('未匹配'):][:80]!r}")


# ============================================================
# 3. 漂移：演示数据必须显式声明
# ============================================================
print("\n[3] 漂移段落")
d = _base(drift={
    "ready": True, "reason": "",
    "fetch_days": ["2026-12-15", "2026-12-16", "2026-12-17"],
    "fetch_slots": ["2026-12-15 07:00", "2026-12-16 07:00", "2026-12-17 18:41"],
    "sources": {"live": 1, "demo": 2,
                "demo_slots": ["2026-12-15 07:00", "2026-12-16 07:00"],
                "has_demo": True},
    "n_targets": 3, "n_changed": 1,
    "summary": {"headline": "3 个采集日 3 个时次，覆盖 3 个目标日"},
    "changed_targets": [{
        "forecast_date": "2026-12-18", "n_versions": 3,
        "high_first": 5.0, "high_last": 1.0, "low_first": -1.0, "low_last": -3.0,
        "text_first": "多云", "text_last": "小雪",
    }],
    "weather_changes": [], "chart": str(_tmp / "forecast_drift.html"),
})
p = _write(d, "r4.json")
text = report.render_report(p, _tmp / "r4.md").read_text(encoding="utf-8")

check("漂移 ready 时给 headline", "3 个采集日 3 个时次" in text)
check("演示数据被显式声明", "演示时次" in text, "演示数据没声明，等于伪造实验记录")
check("声明里给出去除命令", "seed_drift_demo.py --purge" in text)
check("标明真实与演示的时次数", "1 个真实采集时次" in text and "2 个演示时次" in text,
      "来源数量没写清")
check("改口表列出目标日", "| 2026-12-18 | 3 |" in text, "改口表缺行")
check("改口表含温度演进", "5.0→1.0" in text)
check("改口表含现象演进", "多云→小雪" in text)
check("漂移图列入图表清单", "forecast_drift.html" in text)
check("有漂移图时不再说未生成", "未生成" not in text)


# ============================================================
# 4. 离线重放：不伪装成刚采集
# ============================================================
print("\n[4] 离线重放")
d = _base(offline_replay=True, clean_report={
    "offline_replay": True, "inherited_from": "2026-12-17 18:47:43",
    "note": "采集口径继承自真实采集 2026-12-17 18:47:43；本次未联网"})
p = _write(d, "r5.json")
text = report.render_report(p, _tmp / "r5.md").read_text(encoding="utf-8")

check("标明离线重放", "离线重放" in text)
check("给出继承来源", "2026-12-17 18:47:43" in text)
check("离线时不列本次清洗统计", "原始 7 条 → 有效" not in text,
      "离线重放不该显示本次清洗条数")


# ============================================================
# 5. 缺字段不编造
# ============================================================
print("\n[5] 缺字段不编造")
p = _write({"city": "郑州", "generated_at": "2026-12-17 10:00:00"}, "r6.json")
try:
    out = report.render_report(p, _tmp / "r6.md")
    text = out.read_text(encoding="utf-8")
    ok = True
    err = ""
except Exception as exc:                                        # noqa: BLE001
    ok, err, text = False, str(exc), ""
check("极简 result.json 不抛异常", ok, err)
check("缺 advice 时仍出报告", "## 三、逐日建议" in text, "缺 advice 就崩了")
check("缺 alarm 时按无预警处理", "当前无官方预警" in text)
check("缺 drift 时说明跳过", "原因未知" in text or "跳过" in text)


print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

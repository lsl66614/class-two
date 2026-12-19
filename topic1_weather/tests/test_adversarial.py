"""
[INPUT]: 依赖 clean.clean_daily / report.render_report；不碰生产 data/weather.db
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_adversarial.py
[POS]: 对抗性测试（2026-12-19 补）。与课题二那份同构的思路：专打「什么输入会让它错」。
       课题一实测出的两个弱点：
       1. 接口改版少回一个风字段 → KeyError 崩掉整轮采集（响崩）
       2. 平台改日期格式 → 日期步静默剔光全部行（静默，与课题二修前同构）
       修法与课题二同构：字段兜底 + all_dates_bad 报警签名 + report 告警块。
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import json
import sys
import tempfile
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config  # noqa: E402
import db      # noqa: E402

_tmp_root = Path(tempfile.mkdtemp())
config.DSN = f"sqlite:///{(_tmp_root / 'adv.db').as_posix()}"
db._engine = None
db.init_schema()

import clean     # noqa: E402
import report    # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def day(date="2026-12-18", high="5", low="-2", **kw):
    base = {"date": date, "high": high, "low": low, "dayText": "晴",
            "nightText": "晴", "dayWindDirection": "北风", "dayWindScale": "3级",
            "nightWindDirection": "北风", "nightWindScale": "3级"}
    base.update(kw)
    return base


# ---------------------------------------------------------------
print("=" * 60)
print("[1] 字段缺失：接口改版少回字段不该崩整轮")
print("=" * 60)

df, rep = clean.clean_daily([day()], "郑州")
check("字段齐全时 missing_field 不置位", rep.get("missing_field") is None
      or rep.get("missing_field") == 0)

# 少回夜间风两个字段
df2, rep2 = clean.clean_daily(
    [{"date": "2026-12-18", "high": "5", "low": "-2", "dayText": "晴",
      "nightText": "晴", "dayWindDirection": "北风", "dayWindScale": "3级"}],
    "郑州")
check("缺 nightWindDirection/Scale → 不崩，行保留",
      len(df2) == 1 and rep2.get("missing_field", 0) == 2,
      f"实际 {len(df2)} 行 missing_field={rep2.get('missing_field')}")
check("缺字段时夜间风为 None（不出现 'nan' 字符串）",
      df2.iloc[0]["night_wind"] is None)

# 少回白天风
df3, rep3 = clean.clean_daily(
    [{"date": "2026-12-18", "high": "5", "low": "-2", "dayText": "晴",
      "nightText": "晴", "nightWindDirection": "北风", "nightWindScale": "3级"}],
    "郑州")
check("缺 dayWindDirection/Scale → 同样不崩", len(df3) == 1)

# ---------------------------------------------------------------
print("\n[2] 日期格式变化：静默全剔的报警签名")
print("=" * 60)

df4, rep4 = clean.clean_daily([day(date="2026年12月18日")], "郑州")
check("「2026年12月18日」中文日期被剔除",
      len(df4) == 0 and rep4["dropped_invalid_date"] == 1)
check("唯独日期步剔光 → all_dates_bad=True（报警签名）",
      rep4.get("all_dates_bad") is True,
      f"实际 {rep4.get('all_dates_bad')}")

# 对照：日期坏 + 价格坏 → 日期步先剔光整行，温度步没机会剔——
# 签名条件（日期==raw）仍成立，报警是对的：整轮产出为空，必须让人知道
df5, rep5 = clean.clean_daily(
    [day(date="2026年12月18日", high="abc")], "郑州")
check("日期坏整行先剔光 → all_dates_bad 仍置位（产出为空必须报警）",
      rep5.get("all_dates_bad") is True)

# 空输入不报警，且 report 同构（main 无条件读 report["clean"]）
df6, rep6 = clean.clean_daily([], "郑州")
check("空输入不报警", rep6.get("all_dates_bad") is not True)
check("空输入 report 含 clean 键（main 无条件读它）",
      rep6.get("clean") == 0, f"实际键 {sorted(rep6.keys())}")

# ---------------------------------------------------------------
print("\n[3] 温度边界：插值与越界")
print("=" * 60)

# 插值：序列中间 None → 线性补
df7, rep7 = clean.clean_daily(
    [day(date="2026-12-18", high="10"), day(date="2026-12-19", high=None),
     day(date="2026-12-20", high="14")], "郑州")
check("中间行 None 温度线性插值补上（10 与 14 之间 → 12）",
      df7.iloc[1]["high_temp"] == 12.0,
      f"实际 {df7.iloc[1]['high_temp']}")
check("补插计数 = 1", rep7["filled_missing_temp"] == 1)

# 越界只置空不删行（TEMP_MIN=-50 / TEMP_MAX=50）
df8, rep8 = clean.clean_daily([day(high="60", low="-60")], "郑州")
check("越界温度置空（NaN），行保留（天气现象不丢）",
      len(df8) == 1 and pd.isna(df8.iloc[0]["high_temp"])
      and pd.isna(df8.iloc[0]["low_temp"]),
      f"实际 high={df8.iloc[0]['high_temp']} low={df8.iloc[0]['low_temp']}")
check("越界计数 = 2", rep8["dropped_out_of_range"] == 2)

# 边界值保留
df9, _ = clean.clean_daily([day(high="50", low="-50")], "郑州")
check("恰好等于阈值（50 / -50）保留", len(df9) == 1)

# ---------------------------------------------------------------
print("\n[4] report：告警块的端到端渲染")
print("=" * 60)

_bad = _tmp_root / "result_bad.json"
_bad.write_text(json.dumps({
    "city": "郑州", "generated_at": "2026-12-19 10:00:00",
    "clean_report": {"raw": 7, "clean": 0, "all_dates_bad": True,
                     "dropped_invalid_date": 7},
    "alarms": {}, "summary": {}, "advice": [],
}, ensure_ascii=False), encoding="utf-8")
report.render_report(_bad, _tmp_root / "report_bad.md")
check("all_dates_bad=True → report.md 出现告警块",
      "**告警：全部行的日期解析失败**" in
      (_tmp_root / "report_bad.md").read_text(encoding="utf-8"))

_mf = _tmp_root / "result_mf.json"
_mf.write_text(json.dumps({
    "city": "郑州", "generated_at": "2026-12-19 10:00:00",
    "clean_report": {"raw": 1, "clean": 1, "missing_field": 2},
    "alarms": {}, "summary": {}, "advice": [],
}, ensure_ascii=False), encoding="utf-8")
report.render_report(_mf, _tmp_root / "report_mf.md")
check("missing_field → report.md 出现缺字段提示",
      "接口缺字段" in (_tmp_root / "report_mf.md").read_text(encoding="utf-8"))

_old = _tmp_root / "result_old.json"
_old.write_text(json.dumps({
    "city": "郑州", "generated_at": "2026-12-17 10:00:00",
    "clean_report": {"raw": 7, "clean": 7},
    "alarms": {}, "summary": {}, "advice": [],
}, ensure_ascii=False), encoding="utf-8")
report.render_report(_old, _tmp_root / "report_old.md")
check("旧 result.json 无新键 → 兼容渲染不崩", True)

print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

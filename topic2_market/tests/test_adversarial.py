"""
[INPUT]: 依赖临时 SQLite 库；依赖 clean.parse_price / clean.split_place / clean.clean /
         fetcher.crawl（假 fetch_page）/ checkpoint.RunCheckpoint；不碰生产 data/market.db
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_adversarial.py
[POS]: 对抗性测试（2026-12-19 补）。不找「功能对不对」，专打「什么输入会让它错」：
       负数价格漏剔除、直辖市城市拆不出、日期格式变化静默全剔、并发断点交错、
       产地串边界、单位写法边界。每条先验证当前真实行为，再决定修不修。
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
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
config.OUTPUT_DIR = _tmp_root / "output"
config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
db._engine = None
db.init_schema()

# CKPT_DIR 在 checkpoint import 时绑定，必须在 import 前重定向——
# 否则测试的并发写会落进生产 data/.checkpoint/rows.jsonl
config.DATA_DIR = _tmp_root / "data"
config.DATA_DIR.mkdir(parents=True, exist_ok=True)

import clean     # noqa: E402
import fetcher   # noqa: E402
import checkpoint  # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def row(price_raw, place="山东临沂市沂南县", trade_date="2026-12-18",
       product="红富士", category="苹果", page=1):
    return {"trade_date": trade_date, "product": product, "place": place,
            "price_raw": price_raw, "page": page, "category": category,
            "breed_filter": product, "province_filter": "全国"}


# ---------------------------------------------------------------
print("=" * 60)
print("[1] parse_price：负号与小数边界")
print("=" * 60)

check("「-1.5元/斤」负号被捕获 → (-1.5, '斤')（2026-12-19 修）",
      clean.parse_price("-1.5元/斤") == (-1.5, "斤"),
      f"实际 {clean.parse_price('-1.5元/斤')}")
check("「1.5元/斤」正常解析", clean.parse_price("1.5元/斤") == (1.5, "斤"))
check("「0元/斤」解析出 0（合法低价，不算无价格）",
      clean.parse_price("0元/斤") == (0.0, "斤"))
check("「1.02元/斤」两位小数", clean.parse_price("1.02元/斤") == (1.02, "斤"))
check("「12元/箱」单位原样返回", clean.parse_price("12元/箱") == (12.0, "箱"))
check("「5 元 / 斤」空格宽松解析", clean.parse_price("5 元 / 斤") == (5.0, "斤"))
check("「元/斤」无数字 → (None, None)", clean.parse_price("元/斤") == (None, None))
check("空字符串 → (None, None)", clean.parse_price("") == (None, None))
check("None → (None, None)", clean.parse_price(None) == (None, None))
check("「5元/斤」无空格", clean.parse_price("5元/斤") == (5.0, "斤"))
check("「5.5.5元/斤」畸形数字 → float 抛 ValueError → (None, None)",
      clean.parse_price("5.5.5元/斤") == (None, None))

# ---------------------------------------------------------------
print("\n[2] split_place：产地串边界")
print("=" * 60)

check("「黑龙江哈尔滨市」省=黑龙江（长名前缀优先）",
      clean.split_place("黑龙江哈尔滨市")["prov"] == "黑龙江")
check("「内蒙古呼和浩特市」省=内蒙古",
      clean.split_place("内蒙古呼和浩特市")["prov"] == "内蒙古")
check("「云南昭通市」省=云南 市=昭通市",
      (lambda r: r["prov"] == "云南" and r["city"] == "昭通市")(clean.split_place("云南昭通市")))
check("「山东临沂市沂南县」三级全拆出",
      (lambda r: r["prov"] == "山东" and r["city"] == "临沂市" and r["county"] == "沂南县")
      (clean.split_place("山东临沂市沂南县")))
check("「北京市朝阳区」直辖市：prov=北京，city/county=None，区落 detail",
      (lambda r: r["prov"] == "北京" and r["city"] is None and r["county"] is None
       and r["detail"] == "朝阳区")(clean.split_place("北京市朝阳区")))
check("「重庆市渝中区」同理：区落 detail",
      (lambda r: r["prov"] == "重庆" and r["detail"] == "渝中区")
      (clean.split_place("重庆市渝中区")))
check("「全国」产地串：prov=None（不动产地原文）",
      clean.split_place("全国")["prov"] is None)
check("「未知产地」拆不出省：prov=None，detail 保留原文",
      clean.split_place("未知产地")["prov"] is None
      and clean.split_place("未知产地")["detail"] == "未知产地")
check("「山东临沂市市场」：懒惰回溯越过首个市，city=临沂市，detail=市场",
      (lambda r: r["city"] == "临沂市" and r["detail"] == "市场")
      (clean.split_place("山东临沂市市场")))
check("「广西南宁市武鸣县」自治区市名",
      (lambda r: r["prov"] == "广西" and r["city"] == "南宁市" and r["county"] == "武鸣县")
      (clean.split_place("广西南宁市武鸣县")))
check("「新疆乌鲁木齐市天山区」",
      (lambda r: r["prov"] == "新疆" and r["city"] == "乌鲁木齐市" and r["county"] == "天山区")
      (clean.split_place("新疆乌鲁木齐市天山区")))

# ---------------------------------------------------------------
print("\n[3] clean：整表清洗的边界与静默剔除")
print("=" * 60)

# 负数价格：parse_price 现捕获负号 → -3.0 元/公斤 < PRICE_MIN → 越界剔除
df_neg, rep_neg = clean.clean([row("-1.5元/斤", place="山东临沂市沂南县")])
check("「-1.5元/斤」负号捕获后按负值剔除（越界）",
      len(df_neg) == 0 and rep_neg["drop_out_of_range"] == 1,
      f"实际 {len(df_neg)} 行 drop_out_of_range={rep_neg['drop_out_of_range']}")
check("parse_price 直接返回负数", clean.parse_price("-1.5元/斤") == (-1.5, "斤"))

# 日期格式变化：平台改格式 → 全部剔除，但不再静默（all_dates_bad 报警）
df_date, rep_date = clean.clean([row("5元/斤", trade_date="2026年12月18日")])
check("「2026年12月18日」中文日期被剔除",
      len(df_date) == 0 and rep_date["drop_bad_date"] == 1,
      f"实际 {len(df_date)} 行 drop_bad_date={rep_date['drop_bad_date']}")
check("全部行死在日期步 → all_dates_bad=True（报警签名）",
      rep_date.get("all_dates_bad") is True,
      f"实际 {rep_date.get('all_dates_bad')}")

# 签名只在「唯独日期剔光」时置位：价格步也剔了行 → 正常数据质量剔除，不报警
df_mixed, rep_mixed = clean.clean([
    row("5元/斤", trade_date="2026年12月18日"),   # 日期坏
    row("元/斤", trade_date="2026-12-18"),        # 无价格
])
check("日期步与价格步同时剔行 → all_dates_bad 不置位（正常剔除）",
      rep_mixed.get("all_dates_bad") is not True
      and rep_mixed["drop_no_price"] == 1 and rep_mixed["drop_bad_date"] == 1,
      f"实际 {rep_mixed.get('all_dates_bad')}")
check("空输入不报警", clean.clean([])[1].get("all_dates_bad") is not True)

df_date2, _ = clean.clean([row("5元/斤", trade_date="2026/12/18")])
check("「2026/12/18」斜杠日期能解析（不剔除）", len(df_date2) == 1)

# 空 place：不拆省，但行保留
df_place, _ = clean.clean([row("5元/斤", place="")])
check("空 place 不剔除行（prov=None 但行保留）", len(df_place) == 1)

# 全部行被剔光：正常返回空表不崩
df_empty, rep_empty = clean.clean([])
check("空输入返回同构空表 + 完整 report", len(df_empty) == 0 and "clean" in rep_empty)

# 价格边界：恰好等于阈值
df_min, _ = clean.clean([row("0.05元/斤")])          # 0.05×2=0.1 = PRICE_MIN
df_max, _ = clean.clean([row("250元/斤")])           # 250×2=500 = PRICE_MAX
check("0.1 元/公斤边界值保留（左闭）", len(df_min) == 1)
check("500 元/公斤边界值保留（右闭）", len(df_max) == 1)
df_over, _ = clean.clean([row("250.01元/斤")])       # 500.02 > PRICE_MAX
check("500.02 元/公斤越界剔除", len(df_over) == 0)

# ---------------------------------------------------------------
print("\n[4] fetcher.crawl：stop_reason 映射的对抗输入")
print("=" * 60)

_orig = fetcher.fetch_page


def fake(*a, **k):
    return [], None, False


fetcher.fetch_page = fake
try:
    r = fetcher.crawl("苹果", 2001636, "测试", 1, "全国", 0, max_pages=3)
    check("0 条且无声明总数 → structure_changed（改版信号）",
          r["stop_reason"] == "structure_changed", f"实际 {r['stop_reason']}")
finally:
    fetcher.fetch_page = _orig


def fake_zero(*a, **k):
    return [], 0, False


fetcher.fetch_page = fake_zero
try:
    r = fetcher.crawl("苹果", 2001636, "测试", 1, "全国", 0, max_pages=3)
    check("0 条且声明 0 → no_data（平台确认无行情）",
          r["stop_reason"] == "no_data", f"实际 {r['stop_reason']}")
finally:
    fetcher.fetch_page = _orig


def fake_wall(*a, **k):
    return [], None, True


fetcher.fetch_page = fake_wall
try:
    r = fetcher.crawl("苹果", 2001636, "测试", 1, "全国", 0, max_pages=3)
    check("登录墙优先于 structure_changed", r["stop_reason"] == "login_wall")
finally:
    fetcher.fetch_page = _orig


_CALLS = {"page": 0}
_P15 = [{"trade_date": "2026-12-18", "product": "红富士",
         "place": "山东临沂市沂南县", "price_raw": "5元/斤", "page": 1}
        for _ in range(15)]


def fake_declared(*a, **k):
    # 第 1 页 15 条、声明总数 15：收满即停，不需要第 2 页
    _CALLS["page"] += 1
    if _CALLS["page"] == 1:
        return _P15, 15, False
    return [], 15, False


fetcher.fetch_page = fake_declared
try:
    r = fetcher.crawl("苹果", 2001636, "测试", 1, "全国", 0, max_pages=5)
    check("第 1 页收满 15 条（声明 15）→ reached_total，只打 1 页",
          r["stop_reason"] == "reached_total" and len(r["rows"]) == 15
          and _CALLS["page"] == 1,
          f"实际 {r['stop_reason']} {len(r['rows'])} 条 {_CALLS['page']} 页")
finally:
    fetcher.fetch_page = _orig

# reached_total 的实际触发条件：声明 17 条、第 1 页 15 条、第 2 页 3 条
_CALLS["page"] = 0
_P3 = [{"trade_date": "2026-12-18", "product": "红富士",
        "place": "山东临沂市沂南县", "price_raw": "5元/斤", "page": 2}
       for _ in range(3)]


def fake_partial(*a, **k):
    _CALLS["page"] += 1
    if _CALLS["page"] == 1:
        return _P15, 17, False
    return _P3, 17, False


fetcher.fetch_page = fake_partial
try:
    r = fetcher.crawl("苹果", 2001636, "测试", 1, "全国", 0, max_pages=5)
    check("声明 17 条、1 页收 15、2 页收 3 → reached_total（15+3>=17）",
          r["stop_reason"] == "reached_total" and len(r["rows"]) == 18,
          f"实际 {r['stop_reason']} {len(r['rows'])} 条")
finally:
    fetcher.fetch_page = _orig

# ---------------------------------------------------------------
print("\n[5] checkpoint：并发与损坏边界")
print("=" * 60)

ckpt_dir = config.DATA_DIR / ".checkpoint"
ckpt_dir.mkdir(parents=True, exist_ok=True)
STATE = ckpt_dir / "state.json"
ROWS = ckpt_dir / "rows.jsonl"


def fresh_ckpt(day: str):
    for p in (STATE, ROWS):
        p.unlink(missing_ok=True)
    return checkpoint.RunCheckpoint.load_or_new(day)


# 并发模拟：两个 RunCheckpoint 交替 append_rows
import threading


def worker(n: int, results: list):
    ck = checkpoint.RunCheckpoint.load_or_new("2026-12-19")
    for i in range(5):
        ck.append_rows([row(f"{n}{i}元/斤", place=f"山东临沂市沂南县{n}{i}号")])
    results.append(len(ck.rows))


results: list[int] = []
threads = [threading.Thread(target=worker, args=(n, results)) for n in ("A", "B")]
for t in threads:
    t.start()
for t in threads:
    t.join()
total_rows = sum(results)
check("两个并发 RunCheckpoint 各写各的行（进程内模拟）",
      total_rows == 10, f"实际 {total_rows}")

# state.json 损坏 → 当全新断点（不崩）
STATE.write_text("{ 半截 JSON", encoding="utf-8")
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-19")
check("state.json 损坏 → 当全新断点，不崩", len(ck.done) == 0 and ck.rows == [])

# rows.jsonl 最后一行截断 → 坏行跳过好行保留
# 前提：state.json 必须存在且 day 匹配——否则走「全新断点」路径，
# load_or_new 会无条件清空 rows.jsonl，截断行根本轮不到解析
ck = fresh_ckpt("2026-12-19")
ck.append_rows([row("5元/斤", place="山东临沂市沂南县")])
GOOD = ('{"trade_date": "2026-12-18", "product": "红富士", "place": "山东临沂市沂南县",'
        ' "price_raw": "5元/斤", "page": 1, "category": "苹果",'
        ' "breed_filter": "红富士", "province_filter": "全国"}\n')
ROWS.write_text(GOOD + '{"trade_date": "2026-12-18", "product": "红富士",\n'
                ' "price_raw": "5元/斤", "page": 1, "category": "苹果",',  # 截断的半截行
                encoding="utf-8")
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-19")
check("rows.jsonl 末行截断 → 跳过坏行、保留好行", len(ck.rows) == 1, f"实际 {len(ck.rows)}")

# 同日重启：done 里的组合被跳过
ck1 = fresh_ckpt("2026-12-19")
ck1.mark_done("苹果|红富士|全国", {"category": "苹果", "breed": "红富士", "prov": "全国",
                                  "got": 15, "declared": 15, "pages": 1,
                                  "stop_reason": "reached_total"})
ck2 = checkpoint.RunCheckpoint.load_or_new("2026-12-19")
check("同日重启：已完成组合被跳过", ck2.is_done("苹果|红富士|全国"))
check("同日重启：resume 不含已完成组合（断点干净）",
      "苹果|红富士|全国" not in ck2.resume)

# 跨日：旧断点被清
ck3 = fresh_ckpt("2026-12-18")
ck3.mark_done("苹果|红富士|全国", {"got": 15, "declared": 15, "pages": 1,
                                  "stop_reason": "reached_total"})
ck4 = checkpoint.RunCheckpoint.load_or_new("2026-12-19")
check("跨日：新 day 的断点不含昨日 done", not ck4.is_done("苹果|红富士|全国"))

# ---------------------------------------------------------------
print("\n[6] report：all_dates_bad 告警的端到端渲染")
print("=" * 60)

import report  # noqa: E402

_bad = _tmp_root / "result_bad.json"
_bad.write_text(json.dumps({
    "generated_at": "2026-12-19 10:00:00", "db_total_rows": 0, "coverage": {},
    "clean_report": {"raw": 100, "clean": 0, "converted": 0,
                     "drop_no_price": 0, "drop_unknown_unit": 0,
                     "drop_out_of_range": 0, "drop_bad_date": 100,
                     "all_dates_bad": True},
    "combos": [], "combo_summary": {},
}, ensure_ascii=False), encoding="utf-8")
_out_bad = _tmp_root / "report_bad.md"
report.render_report(_bad, _out_bad)
_text_bad = _out_bad.read_text(encoding="utf-8")
check("result.json all_dates_bad=True → report.md 出现告警块",
      "**告警：全部行的日期解析失败**" in _text_bad, f"实际 {_text_bad[:200]}")

# 对照：正常轮次（无告警）不渲染告警块
_ok = _tmp_root / "result_ok.json"
_ok.write_text(json.dumps({
    "generated_at": "2026-12-19 10:00:00", "db_total_rows": 100, "coverage": {},
    "clean_report": {"raw": 100, "clean": 90, "converted": 90,
                     "drop_no_price": 5, "drop_unknown_unit": 0,
                     "drop_out_of_range": 0, "drop_bad_date": 5},
    "combos": [], "combo_summary": {},
}, ensure_ascii=False), encoding="utf-8")
_out_ok = _tmp_root / "report_ok.md"
report.render_report(_ok, _out_ok)
check("正常轮次不渲染告警块",
      "**告警：全部行的日期解析失败**" not in _out_ok.read_text(encoding="utf-8"))

# 旧 result.json 无 all_dates_bad 键 → 按 False 读，不崩
_old = _tmp_root / "result_old.json"
_old.write_text(json.dumps({
    "generated_at": "2026-12-17 10:00:00", "db_total_rows": 245, "coverage": {},
    "clean_report": {"raw": 100, "clean": 90, "converted": 90,
                     "drop_no_price": 5, "drop_bad_date": 5},
    "combos": [], "combo_summary": {},
}, ensure_ascii=False), encoding="utf-8")
report.render_report(_old, _tmp_root / "report_old.md")
check("旧 result.json 无 all_dates_bad 键 → 兼容渲染不崩", True)

print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

"""
[INPUT]: 依赖临时 SQLite 库；依赖 db.query_stats / analyze.render_price_trend /
         report.render_report；不碰生产 data/market.db
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_price_trend.py
[POS]: 采集日均价走势按品类拆线的回归测试。核心用例：price_trend 按 (采集日, 品类) 分组、
       均价不跨品类混算、图里每个品类一条线、单采集日降级、旧 result.json 无「品类」列兼容
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import json
import re
import sys
import tempfile
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config  # noqa: E402
import db      # noqa: E402

# 隔离：独立临时库 + 独立 output 目录，绝不写生产库与生产报告
_tmp_root = Path(tempfile.mkdtemp())
config.DSN = f"sqlite:///{(_tmp_root / 'test.db').as_posix()}"
config.OUTPUT_DIR = _tmp_root / "output"
config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
db._engine = None
db.init_schema()

import analyze  # noqa: E402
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


def row(cat, product, prov, price, seq):
    """构造一条能通过 insert_quote_history 的报价；place 逐条不同（主键含 place）。"""
    return {
        "category": cat, "trade_date": "2026-12-16", "product": product,
        "place": f"{prov}某地{seq}", "prov_short": prov, "city": None, "county": None,
        "price_kg": price, "price_raw": f"{price/2}元/斤", "price_unit": "元/斤",
    }


def decode_html(path: str) -> str:
    """pyecharts 把中文写成 \\uXXXX 转义，直接搜中文会落空——转成真中文再断言。"""
    raw = Path(path).read_text(encoding="utf-8")
    return re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), raw)


print("\n[price_trend：按采集日 × 品类分组]")

# 12-17：苹果 6.0/8.0（均价 7.0），土豆 1.0/1.4（均价 1.2）
# 12-18：苹果 5.0/7.0（均价 6.0），土豆 0.8/1.0（均价 0.9）
# 混算 12-17 会是 4.1——若均价跨品类混算，这里的分类断言会当场抓到
db.insert_quote_history(pd.DataFrame([
    row("苹果", "红富士", "山东", 6.0, 1), row("苹果", "红富士", "陕西", 8.0, 2),
    row("土豆", "黄心土豆", "山东", 1.0, 3), row("土豆", "黄心土豆", "甘肃", 1.4, 4),
]), "2026-12-17 10:00:00")
db.insert_quote_history(pd.DataFrame([
    row("苹果", "红富士", "山东", 5.0, 1), row("苹果", "红富士", "陕西", 7.0, 2),
    row("土豆", "黄心土豆", "山东", 0.8, 3), row("土豆", "黄心土豆", "甘肃", 1.0, 4),
]), "2026-12-18 10:00:00")

trend = db.query_stats()["price_trend"]
check("带「品类」列", "品类" in trend.columns, f"得到列 {trend.columns.tolist()}")
check("每天每品类各一行（2 天 × 2 品类 = 4）", len(trend) == 4,
      f"得到 {len(trend)} 行：{trend.to_dict('records')}")
t17 = trend[trend["采集日"] == "2026-12-17"].set_index("品类")
check("12-17 苹果均价 7.0（没被土豆拉低）", t17.loc["苹果", "均价"] == 7.0,
      f"得到 {t17.loc['苹果', '均价']}")
check("12-17 土豆均价 1.2（没被苹果抬高）", t17.loc["土豆", "均价"] == 1.2,
      f"得到 {t17.loc['土豆', '均价']}")
check("条数按品类各自计数", t17.loc["苹果", "条数"] == 2 and t17.loc["土豆", "条数"] == 2,
      f"得到 {t17['条数'].to_dict()}")
check("按采集日、品类升序",
      trend["采集日"].tolist() == ["2026-12-17", "2026-12-17", "2026-12-18", "2026-12-18"]
      and trend["品类"].tolist() == ["土豆", "苹果", "土豆", "苹果"],
      f"得到 {list(zip(trend['采集日'], trend['品类']))}")

print("\n[render_price_trend：每品类一条线]")

path = analyze.render_price_trend(trend)
check("图生成成功（返回路径）", bool(path), f"得到 {path!r}")
if path:
    html = decode_html(path)
    check("图标题说明按品类", "按品类" in html)
    check("两条线：苹果与土豆都在图例/系列里", "苹果" in html and "土豆" in html)
    check("副标题写采集日数", "2 个采集日" in html)
check("单采集日返回空串",
      analyze.render_price_trend(trend[trend["采集日"] == "2026-12-17"]) == "")
old_shape = pd.DataFrame({"采集日": ["2026-12-17", "2026-12-18"], "均价": [4.24, 5.14]})
old_path = analyze.render_price_trend(old_shape)
check("旧结构（无「品类」列）退回单线不崩", bool(old_path), f"得到 {old_path!r}")

print("\n[report：走势表按品类列]")

base = {
    "generated_at": "2026-12-18 10:00:00",
    "db_total_rows": 8,
    "coverage": {"省份": 3, "城市": 0, "品种": 2},
    "by_prov": [],
    "price_trend": trend.to_dict("records"),
    "charts": {"price_trend": "topic2_market/output/price_trend.html"},
}
rp = _tmp_root / "result.json"
rp.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
text = report.render_report(rp, _tmp_root / "out.md").read_text(encoding="utf-8")
check("表头带「品类」列", "| 采集日 | 品类 | 条数 | 均价" in text, "表头没品类列")
check("按品类分开的文字说明", "按品类分开列出" in text)
check("变化句来自 result.json：苹果 7.0→6.0", "苹果 7.0→6.0（-14.3%）" in text,
      "变化句与 result.json 对不上")
check("土豆 1.2→0.9（-25.0%）", "土豆 1.2→0.9（-25.0%）" in text, "土豆变化句缺失")
check("图注改写为按品类",
      "按品类分开的采集日均价走势" in text, "图表清单里的描述没更新")

old_result = dict(base)
old_result["price_trend"] = [{"采集日": "2026-12-17", "条数": 3, "均价": 4.1}]
old_rp = _tmp_root / "old.json"
old_rp.write_text(json.dumps(old_result, ensure_ascii=False), encoding="utf-8")
old_text = report.render_report(old_rp, _tmp_root / "old.md").read_text(encoding="utf-8")
check("旧 result.json（无「品类」）报告不崩且留空位",
      "价格走势" in old_text and "—" in old_text)

print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

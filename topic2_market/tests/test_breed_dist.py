"""
[INPUT]: 依赖临时 SQLite 库；依赖 analyze.render_breed_dist_table / price_bins_by_breed /
         report.render_report；不碰生产 data/market.db
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_breed_dist.py
[POS]: 品种级价格区间分布表的回归测试（2026-12-19 补）。官方要求「统计不同品种的价格
       区间分布」，此前只有 result.json 与报告文字表，没有 HTML 表。新用例钉住：
       矩阵表生成、行列结构、样本不足品种被排除、混合报价行被排除、
       空数据返回空串、报告图表清单含新表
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


def make_all_prices(breeds: dict[str, list[tuple[float, str]]]) -> pd.DataFrame:
    """造 all_prices：breeds = {品类: [(价格, 品种), ...]}。产地列给值以过清洗无关的路径。"""
    rows = []
    for cat, items in breeds.items():
        for price, breed in items:
            rows.append({"price_kg": price, "prov_short": "山东",
                         "品类": cat, "品种": breed})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------
print("=" * 60)
print("[1] render_breed_dist_table：矩阵表生成与结构")
print("=" * 60)

ap = make_all_prices({
    "苹果": [(8.0, "红富士")] * 6 + [(9.0, "红富士")] * 4 + [(6.0, "秦脆")] * 5,
    "土豆": [(1.0, "黄心土豆")] * 7 + [(2.0, "荷兰15")] * 5,
})
bins = analyze.price_bins_by_breed(ap)
# 红富士 8 元 6 条 + 9 元 4 条是同一品种的两批价格，groupby 后是一个组共 10 条；
# 加上秦脆 5 条、黄心土豆 7 条、荷兰15 5 条，共 4 个品种
check("price_bins_by_breed 覆盖两个品类四个品种", len(bins) == 4, f"实际 {len(bins)}")
check("红富士键为「苹果/红富士」", "苹果/红富士" in bins, f"实际 {list(bins)}")

path = analyze.render_breed_dist_table(ap)
check("render_breed_dist_table 返回文件路径", path and Path(path).exists(), str(path))
html = Path(path).read_text(encoding="utf-8")
check("表标题是品种级", "品种级价格区间分布表" in html)
check("行头含红富士与秦脆", "红富士" in html and "秦脆" in html)
check("列头含价格区间", "0-2" in html and "8-10" in html)
# 红富士 8 元 6 条 + 9 元 4 条都落在 8-10 档，单元格是分箱后条数 10
check("单元格数字来自分箱（红富士 8-10 档共 10 条）", ">10<" in html)
check("分箱规则与品类级表一致", "分箱规则与品类级分布表" in html)

# ---------------------------------------------------------------
print("\n[2] 样本不足品种被排除")
print("=" * 60)

ap2 = make_all_prices({
    "苹果": [(8.0, "红富士")] * 6 + [(5.0, "单条品种")],   # 1 条 < PRODUCT_MIN_N
})
bins2 = analyze.price_bins_by_breed(ap2)
check("样本 1 条的品种不进 price_bins_by_breed",
      "苹果/单条品种" not in bins2 and "苹果/红富士" in bins2, f"实际 {list(bins2)}")
html2 = analyze.render_breed_dist_table(ap2)
check("矩阵表里也没有单条品种", "单条品种" not in html2)

# ---------------------------------------------------------------
print("\n[3] product = category 的混合报价不是品种")
print("=" * 60)

ap3 = pd.DataFrame([
    {"price_kg": 8.0, "prov_short": "山东", "品类": "苹果", "品种": "苹果"},   # 混合报价
    {"price_kg": 8.0, "prov_short": "山东", "品类": "苹果", "品种": "红富士"},
] * 5)
bins3 = analyze.price_bins_by_breed(ap3)
check("product=category 的行不进品种表", "苹果/苹果" not in bins3, f"实际 {list(bins3)}")

# ---------------------------------------------------------------
print("\n[4] 空数据与缺列退化")
print("=" * 60)

check("空 DataFrame 返回空串", analyze.render_breed_dist_table(
    pd.DataFrame(columns=["price_kg", "prov_short", "品类", "品种"])) == "")
check("缺「品种」列返回空串", analyze.render_breed_dist_table(
    pd.DataFrame({"price_kg": [1.0], "prov_short": ["山东"], "品类": ["苹果"]})) == "")

# ---------------------------------------------------------------
print("\n[5] 报告图表清单含 breed_dist_table")
print("=" * 60)

result = {
    "charts": {
        "breed_dist_table": "topic2_market/output/breed_dist_table.html",
        "breed_prov_bar": "topic2_market/output/breed_prov_bar.html",
    },
}
rp = _tmp_root / "result.json"
rp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
text = report.render_report(rp, _tmp_root / "out.md").read_text(encoding="utf-8")
check("报告图表清单含 breed_dist_table.html",
      "breed_dist_table.html" in text and "行=品种" in text,
      "图注缺失或描述不对")

print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

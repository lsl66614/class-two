"""
[INPUT]: 依赖临时 SQLite 库；依赖 db.query_stats / analyze.price_bins_by_breed /
         analyze.render_breed_prov_bar / report.render_report；不碰生产 data/market.db
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_breed_prov.py
[POS]: 同品种跨省口径的回归测试。核心用例：by_breed_prov 只留跨>=2省的品种、
       排除 product=category 的混合报价、HAVING 别名在 SQLite 下可用、
       品种级分箱过滤样本不足、报告数字全部指回 result.json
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


def row(cat, product, prov, city, price, place=None, trade_date="2026-12-18"):
    """构造一条能通过 upsert 的报价；place 必须逐条不同（唯一键含 place）。"""
    return {
        "category": cat, "trade_date": trade_date, "product": product,
        "place": place or f"{prov}{city}{trade_date}",
        "prov_short": prov, "city": city, "county": None,
        "price_kg": price, "price_raw": f"{price/2}元/斤", "price_unit": "元/斤",
        "page": 1, "breed_filter": product, "province_filter": prov,
    }


print("\n[by_breed_prov：同品种跨省口径]")

# 红富士：山东 6 条、陕西 6 条（跨 2 省，每省>=PROV_MIN_N=5）
# 嘎啦：只有山东 6 条（单省，应被过滤）
# 苹果混合报价（product==category）：山东 6 条（应被排除，不是品种）
rows = []
for i in range(6):
    rows.append(row("苹果", "红富士", "山东", "烟台市", 6.0 + i, place=f"山东烟台市{i}县"))
    rows.append(row("苹果", "红富士", "陕西", "渭南市", 8.0 + i, place=f"陕西渭南市{i}县"))
    rows.append(row("苹果", "嘎啦", "山东", "临沂市", 5.0 + i, place=f"山东临沂市{i}县"))
    rows.append(row("苹果", "苹果", "山东", "潍坊市", 6.5, place=f"山东潍坊市{i}县"))
db.upsert_quotes(pd.DataFrame(rows), "2026-12-18 09:00:00")

st = db.query_stats()
bp = st["by_breed_prov"]

check("by_breed_prov 键齐全",
      {"品类", "品种", "省份", "条数", "均价"}.issubset(bp.columns),
      f"得到列 {bp.columns.tolist()}")
check("只留跨>=2省的品种（红富士在）",
      set(bp["品种"]) == {"红富士"},
      f"得到品种 {set(bp['品种'])}")
check("单省品种被过滤（嘎啦不在）",
      "嘎啦" not in set(bp["品种"]),
      f"得到 {bp.to_dict('records')}")
check("product=category 混合报价被排除",
      not (bp["品种"] == bp["品类"]).any(),
      f"得到 {bp.to_dict('records')}")
check("红富士跨 2 省",
      set(bp.query("品种=='红富士'")["省份"]) == {"山东", "陕西"},
      f"得到 {bp.to_dict('records')}")
check("HAVING 别名在 SQLite 下可用（每省条数>=PROV_MIN_N）",
      (bp["条数"] >= config.PROV_MIN_N).all(),
      f"得到 {bp['条数'].tolist()}")
hf = bp.query("品种=='红富士'").sort_values("均价", ascending=False)
check("同品种均价跨省可排序（陕西>山东）",
      len(hf) == 2 and hf.iloc[0]["省份"] == "陕西" and hf.iloc[-1]["省份"] == "山东",
      f"得到 {hf[['省份','均价']].to_dict('records')}")

print("\n[price_bins_by_breed：品种级分箱]")

# all_prices 带「品种」列；构造红富士 6 条、嘎啦 2 条、混合报价 5 条
prices = pd.DataFrame(
    [{"品类": "苹果", "品种": "红富士", "price_kg": p} for p in [1, 2, 3, 5, 7, 9]]
    + [{"品类": "苹果", "品种": "嘎啦", "price_kg": p} for p in [8, 9]]
    + [{"品类": "苹果", "品种": "苹果", "price_kg": p} for p in [3, 4, 5, 6, 7]]
)
# 样本下限降到 2，让嘎啦(2条)也能进、混合报价(5条)仍被排除
bins = analyze.price_bins_by_breed(prices, min_n=2)
check("品种级分箱按 品类/品种 命名",
      set(bins) == {"苹果/红富士", "苹果/嘎啦"},
      f"得到 {list(bins)}")
check("product=category 不进品种分箱",
      "苹果/苹果" not in bins,
      f"得到 {list(bins)}")
check("样本不足的品种被过滤",
      "苹果/嘎啦" not in analyze.price_bins_by_breed(prices, min_n=5),
      f"得到 {list(analyze.price_bins_by_breed(prices, min_n=5))}")
check("每个品种分箱占比合计 100",
      all(abs(sum(r["占比"] for r in rows) - 100) < 0.2 for rows in bins.values()),
      f"得到 {bins}")
check("没有品类/品种列时返回空 dict",
      analyze.price_bins_by_breed(pd.DataFrame({"price_kg": [1, 2]})) == {})

print("\n[render_breed_prov_bar：同品种跨省图]")

html_path = analyze.render_breed_prov_bar(bp)
check("图生成成功（返回路径）", bool(html_path), f"得到 {html_path!r}")
if html_path:
    raw = Path(html_path).read_text(encoding="utf-8")
    # pyecharts 把中文写成 \uXXXX 转义，直接搜中文会落空——转成真中文再断言。
    html = raw.encode("ascii", "ignore").decode("ascii")
    import re
    html = re.sub(r"\\u([0-9a-fA-F]{4})",
                  lambda m: chr(int(m.group(1), 16)), html)
    check("图标题含品种名", "红富士" in html, "标题未含品种名")
    check("两个省份都在 x 轴", "山东" in html and "陕西" in html, "省份缺失")
check("空表返回空串", analyze.render_breed_prov_bar(pd.DataFrame()) == "")
check("单省品种不画图",
      analyze.render_breed_prov_bar(bp.query("品种=='嘎啦'")) == "")

print("\n[report：数字指回 result.json]")

# 造一份最小 result.json：同品种跨省数字 + 品种分箱 + 图表路径
result = {
    "generated_at": "2026-12-18 09:00:00",
    "db_total_rows": 24,
    "coverage": {"省份": 2, "城市": 4, "品种": 2},
    "by_prov": [
        {"品类": "苹果", "省份": "陕西", "条数": 3, "均价": 8.0, "最低": 8.0, "最高": 8.0},
        {"品类": "苹果", "省份": "山东", "条数": 3, "均价": 6.0, "最低": 6.0, "最高": 6.0},
    ],
    "by_breed_prov": hf.to_dict("records"),
    "price_bins": {"苹果": [{"区间": "0-2 元/公斤", "条数": 1, "占比": 100.0}]},
    "price_bins_by_breed": bins,
    "charts": {
        "prov_bar": "topic2_market/output/prov_bar.html",
        "breed_prov_bar": "topic2_market/output/breed_prov_bar.html",
    },
}
rp = _tmp_root / "result.json"
rp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
op = report.render_report(rp, _tmp_root / "out.md")
text = op.read_text(encoding="utf-8")

check("报告含同品种跨省小节", "同品种跨省对比" in text, "小节标题缺失")
check("报告里红富士跨省价差来自 result.json",
      "陕西 8.0 元/公斤" in text and "山东 6.0 元/公斤" in text
      and "1.33 倍" in text,
      "价差数字与 result.json 对不上")
check("报告不再说'无法回答同是红富士谁贵谁便宜'",
      "无法回答" not in text,
      "旧结论仍残留")
check("报告含品种级价格区间小节", "按品种划分的价格区间分布" in text, "小节缺失")
check("breed_prov_bar 图列入图表清单",
      "同品种跨省均价对比" in text and "breed_prov_bar.html" in text,
      "图注缺失")
check("旧 result.json（无 by_breed_prov）报告不崩",
      bool(report.render_report(
          (lambda p: (p.write_text(json.dumps({"db_total_rows": 0}, ensure_ascii=False),
                                   encoding="utf-8"), p)[1])(_tmp_root / "old.json"),
          _tmp_root / "old.md")))

print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

"""
[INPUT]: 依赖同目录 clean 的 split_place/parse_price 与 db；依赖临时 SQLite 库隔离，不碰 data/market.db
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_clean.py
[POS]: topic2_market 清洗层与存储层的回归测试。核心用例是"云南昭通市"这类省名+市名连写、
       "元/斤"换算成"元/公斤"、以及历史表按采集日分组的行为
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import sys
import tempfile
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config  # noqa: E402
import db      # noqa: E402

# 隔离：每个测试文件用独立临时库，绝不写生产 market.db
_tmp = Path(tempfile.mkdtemp()) / "test.db"
config.DSN = f"sqlite:///{_tmp.as_posix()}"
db._engine = None
db.init_schema()

import clean  # noqa: E402
import analyze  # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


# ==================== 产地拆分 ====================
print("\n[产地拆分]")

r = clean.split_place("云南昭通市")
check("省名+市名连写能拆开", r["prov"] == "云南" and r["city"] == "昭通市",
      f"得到 {r}")
check("连写不把整串当省名", r["prov"] != "云南昭通市", f"得到 {r}")

r = clean.split_place("山东省烟台市栖霞市")
check("带'省'后缀能剥掉", r["prov"] == "山东", f"得到 {r}")
check("县级市能拆出", r["county"] == "栖霞市", f"得到 {r}")

r = clean.split_place("黑龙江哈尔滨市")
check("三字省优先匹配", r["prov"] == "黑龙江" and r["city"] == "哈尔滨市", f"得到 {r}")

r = clean.split_place("内蒙古自治区赤峰市")
check("自治区后缀能剥掉", r["prov"] == "内蒙古", f"得到 {r}")

r = clean.split_place("烟台市")
check("无省名时 prov 为 None", r["prov"] is None, f"得到 {r}")
check("无省名时整串进 detail", r["detail"] == "烟台市", f"得到 {r}")

r = clean.split_place(None)
check("None 输入不报错", r == {"prov": None, "city": None, "county": None, "detail": None},
      f"得到 {r}")

r = clean.split_place("")
check("空串输入不报错", r["prov"] is None, f"得到 {r}")

# 市场不是地名，"烟台市场"不能拆出市
r = clean.split_place("山东烟台市场")
check("'市场'不被当成市", r["city"] != "烟台市", f"得到 {r}")

# ==================== 价格解析 ====================
print("\n[价格解析]")

check("元/斤", clean.parse_price("1.02元/斤") == (1.02, "斤"),
      f"得到 {clean.parse_price('1.02元/斤')}")
check("元/公斤", clean.parse_price("2.5元/公斤") == (2.5, "公斤"),
      f"得到 {clean.parse_price('2.5元/公斤')}")
check("元/千克归一为公斤", clean.parse_price("3元/千克") == (3.0, "千克"),
      f"得到 {clean.parse_price('3元/千克')}")
check("元/kg", clean.parse_price("3.2元/kg") == (3.2, "kg"),
      f"得到 {clean.parse_price('3.2元/kg')}")
check("元/吨", clean.parse_price("8000元/吨") == (8000.0, "吨"),
      f"得到 {clean.parse_price('8000元/吨')}")
check("空格容错", clean.parse_price("1.5 元 / 斤") == (1.5, "斤"),
      f"得到 {clean.parse_price('1.5 元 / 斤')}")
check("无数值返回 None", clean.parse_price("面议") == (None, None),
      f"得到 {clean.parse_price('面议')}")
check("None 输入不报错", clean.parse_price(None) == (None, None),
      f"得到 {clean.parse_price(None)}")
check("空串输入不报错", clean.parse_price("") == (None, None),
      f"得到 {clean.parse_price('')}")

# ==================== 清洗主流程 ====================
print("\n[清洗主流程]")


def _row(price_raw, place="山东烟台市", trade_date="2026-12-16", product="红富士"):
    return {"trade_date": trade_date, "product": product, "place": place,
            "price_raw": price_raw, "page": 1, "category": "苹果",
            "breed_filter": "苹果", "province_filter": "山东"}


df, rep = clean.clean([_row("5.00元/斤")])
check("斤→公斤换算 ×2", float(df.iloc[0]["price_kg"]) == 10.0,
      f"得到 {df.iloc[0]['price_kg']}")
check("换算条数计入报告", rep["converted"] == 1, f"得到 {rep['converted']}")
check("省名去掉后缀", df.iloc[0]["prov_short"] == "山东", f"得到 {df.iloc[0]['prov_short']}")

df, rep = clean.clean([_row("面议")])
check("无价格被剔除", rep["drop_no_price"] == 1 and rep["clean"] == 0, f"得到 {rep}")

df, rep = clean.clean([_row("5元/箱")])
check("未知单位被剔除", rep["drop_unknown_unit"] == 1, f"得到 {rep}")

df, rep = clean.clean([_row("0.01元/斤")])
check("低于下限被剔除", rep["drop_out_of_range"] == 1, f"得到 {rep}")

df, rep = clean.clean([_row("5000元/公斤")])
check("高于上限被剔除", rep["drop_out_of_range"] == 1, f"得到 {rep}")

df, rep = clean.clean([_row("5元/斤", trade_date="不是日期")])
check("坏日期被剔除", rep.get("drop_bad_date") == 1, f"得到 {rep}")

df, rep = clean.clean([])
check("空输入返回空表", df.empty and rep["raw"] == 0, f"得到 {rep}")

# ==================== 历史表 ====================
print("\n[历史表]")

H = {"category": "苹果", "trade_date": "2026-12-16", "product": "红富士",
     "place": "山东烟台市", "prov_short": "山东", "city": "烟台市", "county": None,
     "price_kg": 5.0, "price_raw": "2.5元/斤", "price_unit": "斤",
     "page": 1, "province_filter": "山东"}


def _hdf(price_kg):
    d = dict(H)
    d["price_kg"] = price_kg
    return pd.DataFrame([d])


db.insert_quote_history(_hdf(5.0), "2026-12-15 10:00:00")
db.insert_quote_history(_hdf(5.5), "2026-12-16 10:00:00")
db.insert_quote_history(_hdf(6.0), "2026-12-17 10:00:00")
trend = db.query_stats()["price_trend"]
check("三个采集日各一行", len(trend) == 3, f"得到 {len(trend)} 行：{trend.to_dict('records')}")
check("按采集日升序", trend["采集日"].tolist() == ["2026-12-15", "2026-12-16", "2026-12-17"],
      f"得到 {trend['采集日'].tolist()}")
check("均价随采集日变化", trend["均价"].tolist() == [5.0, 5.5, 6.0],
      f"得到 {trend['均价'].tolist()}")

# 同一天重跑只留最后一次：日粒度走势不需要区分同一天内的抖动
db.insert_quote_history(_hdf(9.9), "2026-12-17 20:00:00")
trend = db.query_stats()["price_trend"]
check("同日重跑不新增行", len(trend) == 3, f"得到 {len(trend)} 行")
check("同日重跑覆盖为最新值", trend.iloc[-1]["均价"] == 9.9,
      f"得到 {trend.iloc[-1]['均价']}")

# 快照表与历史表必须互不干扰：快照仍然只有 1 行（唯一键幂等）
n = db.upsert_quotes(pd.DataFrame([H]), "2026-12-17 10:00:00")
check("快照表写入返回行数", n == 1, f"得到 {n}")
import sqlite3  # noqa: E402

with sqlite3.connect(_tmp) as c:
    snap = c.execute("SELECT COUNT(*) FROM market_quote").fetchone()[0]
    hist = c.execute("SELECT COUNT(*) FROM market_quote_history").fetchone()[0]
check("快照表仍只有 1 行", snap == 1, f"得到 {snap}")
check("历史表仍有 3 行", hist == 3, f"得到 {hist}")

# 空 DataFrame 不报错
check("空表追加返回 0", db.insert_quote_history(pd.DataFrame(), "2026-12-18 10:00:00") == 0)

# ==================== 多品类聚合 ====================
print("\n[多品类聚合]")

# 造两个品类：苹果 10 元/公斤、土豆 1 元/公斤。混算会把"最低省份"判成土豆产区，
# 那不是地域便宜，是品类不同——所以 by_prov / by_product 必须带品类维度。
P = {"trade_date": "2026-12-16", "county": None,
     "price_raw": "", "price_unit": "公斤", "page": 1, "province_filter": ""}
# 快照表唯一键是 (category, trade_date, product, place)，同 place 会被去重成 1 行。
# 因此每行换一个产地，模拟"同省不同县"的真实采集形态。
rows = []
for i in range(6):
    rows.append({**P, "category": "苹果", "product": "红富士", "place": f"山东烟台市{i}县",
                 "prov_short": "山东", "city": "烟台市", "price_kg": 10.0})
for i in range(6):
    rows.append({**P, "category": "土豆", "product": "荷兰15", "place": f"内蒙古呼和浩特市{i}县",
                 "prov_short": "内蒙古", "city": "呼和浩特市", "price_kg": 1.0})
db.upsert_quotes(pd.DataFrame(rows), "2026-12-17 11:00:00")
st = db.query_stats()

check("by_prov 带品类列", "品类" in st["by_prov"].columns,
      f"得到列 {st['by_prov'].columns.tolist()}")
check("by_prov 两品类各一行", len(st["by_prov"]) == 2,
      f"得到 {st['by_prov'].to_dict('records')}")
check("苹果省份不被土豆拉低",
      float(st["by_prov"].query("品类=='苹果'")["均价"].iloc[0]) > 8.0,
      f"得到 {st['by_prov'].to_dict('records')}")
check("by_product 带品类列", "品类" in st["by_product"].columns)
check("all_prices 带品类列", "品类" in st["all_prices"].columns)

# 价格区间必须按品类分别统计：土豆全在 0-2 档，苹果全在 8-10 档
bins = analyze.price_bins_by_category(st["all_prices"])
check("分品类切箱有两个品类", set(bins) == {"苹果", "土豆"}, f"得到 {list(bins)}")
apple_low = next(r for r in bins["苹果"] if r["区间"].startswith("0-2"))
check("苹果 0-2 档不含土豆", apple_low["条数"] == 0, f"得到 {apple_low}")
apple_8 = next(r for r in bins["苹果"] if r["区间"].startswith("10-15"))
check("苹果落在 10-15 档（分箱左闭右开，10.0 不进 8-10）",
      apple_8["条数"] == 6, f"得到 {apple_8}")
potato_low = next(r for r in bins["土豆"] if r["区间"].startswith("0-2"))
check("土豆落在 0-2 档", potato_low["条数"] == 6, f"得到 {potato_low}")

check("last_fetched_at 返回真实采集时间",
      db.last_fetched_at() == "2026-12-17 11:00:00", f"得到 {db.last_fetched_at()}")

# ==================== 多品类聚合的三个修正 ====================
print("\n[多品类聚合修正]")

# 修正一：product == category 的行不是品种，是"全国口径不筛品种"时的混合报价。
# 把它当成叫「苹果」的品种排进榜，读者会以为存在这个品种，而它的均价
# 其实是全部品种的混合值——既不是品种均价，又把其他品种的位次挤乱。
rows2 = [
    {**P, "category": "苹果", "product": "苹果", "place": f"山东济南市{i}县",
     "prov_short": "山东", "city": "济南市", "price_kg": 5.0}
    for i in range(6)
]
db.upsert_quotes(pd.DataFrame(rows2), "2026-12-17 11:30:00")
st2 = db.query_stats()
breeds = st2["by_product"]["品种"].tolist()
check("product==category 的行不进品种榜", "苹果" not in breeds, f"得到 {breeds}")
check("真实品种仍在品种榜", "红富士" in breeds, f"得到 {breeds}")

# 修正二：城市榜必须带品类。15 个城市同时有苹果与土豆报价，
# 混合均价既不是苹果价也不是土豆价，却会以「潍坊 6.5 元」挤进高价城市榜。
check("by_city 带品类列", "品类" in st2["by_city"].columns,
      f"得到列 {st2['by_city'].columns.tolist()}")
check("by_city 同城市两品类各一行",
      len(st2["by_city"].query("城市=='济南市'")) == 1
      and len(st2["by_city"].query("城市=='烟台市'")) == 1,
      f"得到 {st2['by_city'].to_dict('records')}")

# 修正三：by_cat_prov 只保留两品类都有样本的省份。
# 旧 SQL 只写了 HAVING 条数>=3，注释却说"只保留两边都有样本"，
# 实际返回 13 个单边省份，全靠 analyze 层 dropna 兜底。
# 造一个两边都有（山东）与一个单边（内蒙古只有土豆）的对照：
# 断言结果里只剩山东，内蒙古被过滤掉。
rows3 = [
    {**P, "category": "土豆", "product": "荷兰15", "place": f"山东潍坊市{i}县",
     "prov_short": "山东", "city": "潍坊市", "price_kg": 1.0}
    for i in range(6)
]
db.upsert_quotes(pd.DataFrame(rows3), "2026-12-17 11:45:00")
st3 = db.query_stats()
cps = st3["by_cat_prov"]
check("by_cat_prov 单边省份被过滤", set(cps["省份"]) == {"山东"},
      f"得到 {set(cps['省份'])}")
check("by_cat_prov 保留的省份两品类齐全",
      set(cps.query("省份=='山东'")["品类"]) == {"苹果", "土豆"},
      f"得到 {cps.to_dict('records')}")

# 修正四（2026-12-19）：by_cat_prov 的每省每品类下限与 PROV_MIN_N 统一（CAT_PROV_MIN_N=5）。
# 旧 SQL 硬编码 3，12-18 结果里广东土豆 3 条、新疆土豆 3 条因此进了跨品类表，
# 给出 10.8 倍 / 7.3 倍价差；同一批省在 by_prov 里被 5 条门槛挡掉，两张表口径打架。
# 造一个两品类各 4 条的河南：两边都有样本，但 4 < 5 → 不该进表。
rows4 = []
for cat, prod, price in (("苹果", "红富士", 8.0), ("土豆", "荷兰15", 1.0)):
    for i in range(4):
        rows4.append({**P, "category": cat, "product": prod,
                      "place": f"河南郑州市{i}县", "prov_short": "河南",
                      "city": "郑州市", "price_kg": price})
db.upsert_quotes(pd.DataFrame(rows4), "2026-12-17 11:50:00")
st4 = db.query_stats()
cps4 = st4["by_cat_prov"]
check("每省每品类 4 条（< CAT_PROV_MIN_N=5）不进 by_cat_prov",
      "河南" not in set(cps4["省份"]), f"得到 {sorted(set(cps4['省份']))}")
check("同一门槛下 by_prov 也不收 4 条的河南（两榜口径一致）",
      "河南" not in set(st4["by_prov"]["省份"]),
      f"得到 {sorted(set(st4['by_prov']['省份']))}")
check("by_cat_prov 每行条数 >= CAT_PROV_MIN_N",
      (cps4["条数"] >= config.CAT_PROV_MIN_N).all(), f"得到 {cps4.to_dict('records')}")

# ==================== province_filter 随 upsert 更新 ====================
print("\n[province_filter 更新]")
# upsert_quotes 的 ON CONFLICT DO UPDATE 原先漏了 province_filter 列：
# 同一行被别的省份口径重抓时，这一列冻结在第一次写入的值。
row_pf = {**P, "category": "苹果", "product": "红富士", "place": "山东烟台市1县",
          "prov_short": "山东", "city": "烟台市", "price_kg": 10.0,
          "province_filter": "全国"}
db.upsert_quotes(pd.DataFrame([row_pf]), "2026-12-17 12:00:00")
with sqlite3.connect(_tmp) as c:
    pf = c.execute(
        "SELECT province_filter FROM market_quote "
        "WHERE category='苹果' AND place='山东烟台市1县'").fetchone()[0]
check("同唯一键再次 upsert 时 province_filter 跟着更新（不再冻结旧值）",
      pf == "全国", f"得到 {pf!r}")

print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

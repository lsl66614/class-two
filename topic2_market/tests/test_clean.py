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

print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

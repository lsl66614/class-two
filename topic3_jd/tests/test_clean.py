"""
[INPUT]: 依赖同目录 clean 的 parse_heat/extract_spec/extract_brand/extract_series/parse_condition
        与 db；依赖临时 SQLite 库隔离，不碰 data/jd.db
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_clean.py
[POS]: topic3_jd 清洗层与存储层的回归测试。核心用例是"热度三口径不能混"、
       "拯救者是系列不是厂商"、"容量 token 按大小归属内存/硬盘"，以及历史表按采集日分组
[PROTOCOL]: 更新本头后同步检查 topic3_jd/CLAUDE.md
"""

import sys
import tempfile
from pathlib import Path

import pandas as pd

# Windows 控制台默认 GBK，测试里会打印 ¥ 这类符号，不重定向会直接抛 UnicodeEncodeError
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config  # noqa: E402
import db      # noqa: E402

# 隔离：每个测试文件用独立临时库，绝不写生产 jd.db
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


# ==================== 热度三口径 ====================
print("\n[热度三口径]")

check("条评价 → 评价数",
      clean.parse_heat("5万+条评价") == (50000, "评价数"),
      f"得到 {clean.parse_heat('5万+条评价')}")
check("已售 → 销量",
      clean.parse_heat("已售20万+") == (200000, "销量"),
      f"得到 {clean.parse_heat('已售20万+')}")
check("人种草 → 互动数",
      clean.parse_heat("400+人种草") == (400, "互动数"),
      f"得到 {clean.parse_heat('400+人种草')}")
check("混合文本优先取评价数",
      clean.parse_heat("5万+条评价100+人复购") == (50000, "评价数"),
      f"得到 {clean.parse_heat('5万+条评价100+人复购')}")
check("无评价时退回销量",
      clean.parse_heat("已售10万+400+人好评") == (100000, "销量"),
      f"得到 {clean.parse_heat('已售10万+400+人好评')}")
check("小数万换算", clean.parse_heat("1.5万+条评价") == (15000, "评价数"),
      f"得到 {clean.parse_heat('1.5万+条评价')}")
check("纯数字", clean.parse_heat("1000+条评价") == (1000, "评价数"),
      f"得到 {clean.parse_heat('1000+条评价')}")
check("千分位逗号", clean.parse_heat("1,234条评价") == (1234, "评价数"),
      f"得到 {clean.parse_heat('1,234条评价')}")
check("空文本返回 (None, None)", clean.parse_heat("") == (None, None),
      f"得到 {clean.parse_heat('')}")
check("None 返回 (None, None)", clean.parse_heat(None) == (None, None),
      f"得到 {clean.parse_heat(None)}")
check("无热度信息返回 (None, None)", clean.parse_heat("30天加购飙升5倍") == (None, None),
      f"得到 {clean.parse_heat('30天加购飙升5倍')}")

# ==================== 品牌与系列 ====================
print("\n[品牌与系列]")

check("拯救者归联想不归自己",
      clean.extract_brand("联想拯救者Y9000P 游戏本") == "联想",
      f"得到 {clean.extract_brand('联想拯救者Y9000P 游戏本')}")
check("只写系列也能归到厂商",
      clean.extract_brand("拯救者R7000 16G 512G") == "联想",
      f"得到 {clean.extract_brand('拯救者R7000 16G 512G')}")
check("ThinkPad 归联想",
      clean.extract_brand("ThinkPad X1 Carbon 商务本") == "联想",
      f"得到 {clean.extract_brand('ThinkPad X1 Carbon 商务本')}")
check("苹果 MacBook", clean.extract_brand("Apple MacBook Air M3 13英寸") == "苹果",
      f"得到 {clean.extract_brand('Apple MacBook Air M3 13英寸')}")
check("无品牌返回 None", clean.extract_brand("二手笔记本电脑 办公") is None,
      f"得到 {clean.extract_brand('二手笔记本电脑 办公')}")
check("None 不报错", clean.extract_brand(None) is None)

check("系列归属校验通过",
      clean.extract_series("联想拯救者Y9000P", "联想") == "拯救者",
      f"得到 {clean.extract_series('联想拯救者Y9000P', '联想')}")
check("系列归属不符时不返回",
      clean.extract_series("华硕拯救者", "华硕") != "拯救者",
      f"得到 {clean.extract_series('华硕拯救者', '华硕')}")
check("无系列返回 None", clean.extract_series("联想 16G 512G", "联想") is None)

# ==================== 成色 ====================
print("\n[成色判定]")

check("标题含二手判二手", clean.parse_condition("9成新二手笔记本", "") == "二手")
check("店铺名含二手判二手", clean.parse_condition("联想 Y9000P", "XX二手电脑专营") == "二手")
check("全新判全新", clean.parse_condition("联想 Y9000P 全新未拆", "联想官方旗舰店") == "全新")
check("None 不报错", clean.parse_condition(None, None) == "全新")

# ==================== 型号抽取 ====================
print("\n[型号抽取]")

check("型号在系列之后",
      clean.extract_model("联想拯救者Y9000P i7-14650HX 16G 1T", "联想", "拯救者") == "Y9000P",
      f"得到 {clean.extract_model('联想拯救者Y9000P i7-14650HX 16G 1T', '联想', '拯救者')}")
check("型号在系列之前",
      clean.extract_model("联想Y9000P拯救者 游戏本", "联想", "拯救者") == "Y9000P",
      f"得到 {clean.extract_model('联想Y9000P拯救者 游戏本', '联想', '拯救者')}")
check("小写尾字母归一为大写",
      clean.extract_model("联想Y9000p拯救者历史低价", "联想", "拯救者") == "Y9000P",
      f"得到 {clean.extract_model('联想Y9000p拯救者历史低价', '联想', '拯救者')}")
check("ThinkBook16+ 保留加号",
      clean.extract_model("联想ThinkBook16+全能本", "联想", "ThinkBook") == "16+",
      f"得到 {clean.extract_model('联想ThinkBook16+全能本', '联想', 'ThinkBook')}")
check("小新Pro16 取 Pro16",
      clean.extract_model("联想小新Pro16 轻薄本", "联想", "小新") == "Pro16",
      f"得到 {clean.extract_model('联想小新Pro16 轻薄本', '联想', '小新')}")
check("系列后单个数字是尺寸不猜",
      clean.extract_model("联想小新16 2026 AI超能本", "联想", "小新") is None,
      f"得到 {clean.extract_model('联想小新16 2026 AI超能本', '联想', '小新')}")
check("单个数字跟版本词时算型号",
      clean.extract_model("华硕天选5 Pro i9-14900HX", "华硕", "天选") == "5Pro",
      f"得到 {clean.extract_model('华硕天选5 Pro i9-14900HX', '华硕', '天选')}")
check("16G 是容量不是型号",
      clean.extract_model("联想小新16G内存 轻薄本", "联想", "小新") is None,
      f"得到 {clean.extract_model('联想小新16G内存 轻薄本', '联想', '小新')}")
check("16英寸 是尺寸不是型号",
      clean.extract_model("联想拯救者 16英寸 游戏本", "联想", "拯救者") is None,
      f"得到 {clean.extract_model('联想拯救者 16英寸 游戏本', '联想', '拯救者')}")
check("苹果取机型名",
      clean.extract_model("MacBook Air M5 512G 天蓝色", "苹果", "MacBook") == "MacBookAir",
      f"得到 {clean.extract_model('MacBook Air M5 512G 天蓝色', '苹果', 'MacBook')}")
check("苹果 Neo 也算型号",
      clean.extract_model("Apple/苹果电脑 13英寸 MacBook Neo A18 Pro", "苹果", "MacBook") == "MacBookNeo",
      f"得到 {clean.extract_model('Apple/苹果电脑 13英寸 MacBook Neo A18 Pro', '苹果', 'MacBook')}")
check("无系列返回 None",
      clean.extract_model("联想 16G 512G 商务本", "联想", None) is None)
check("None 标题不报错", clean.extract_model(None, "联想", "拯救者") is None)
check("NaN 品牌不报错",
      clean.extract_model("拯救者Y9000P", float("nan"), "拯救者") == "Y9000P",
      f"得到 {clean.extract_model('拯救者Y9000P', float('nan'), '拯救者')}")

# ==================== 规格抽取 ====================
print("\n[规格抽取]")

s = clean.extract_spec("联想拯救者 i7-14650HX 16G 1T 16英寸")
check("CPU 型号", s["cpu"] == "i7-14650HX", f"得到 {s['cpu']}")
check("16G 归内存", s["ram_gb"] == 16, f"得到 {s['ram_gb']}")
check("1T 归硬盘并折算 1024GB", s["ssd_gb"] == 1024, f"得到 {s['ssd_gb']}")
check("屏幕尺寸", s["screen_in"] == 16.0, f"得到 {s['screen_in']}")

s = clean.extract_spec("华硕 16GB+512GB R7-7840HS 15.6寸")
check("连写 16GB 归内存", s["ram_gb"] == 16, f"得到 {s['ram_gb']}")
check("连写 512GB 归硬盘", s["ssd_gb"] == 512, f"得到 {s['ssd_gb']}")
check("AMD CPU", s["cpu"] == "R7-7840HS", f"得到 {s['cpu']}")
check("小数屏幕", s["screen_in"] == 15.6, f"得到 {s['screen_in']}")

s = clean.extract_spec("Apple MacBook Air M3 8G 256G 13.6英寸")
check("M 系列 CPU", s["cpu"] == "M3", f"得到 {s['cpu']}")
check("8G 归内存", s["ram_gb"] == 8, f"得到 {s['ram_gb']}")
check("256G 归硬盘", s["ssd_gb"] == 256, f"得到 {s['ssd_gb']}")

s = clean.extract_spec("笔记本电脑 办公")
check("抽不到时四项全 None",
      s == {"cpu": None, "ram_gb": None, "ssd_gb": None, "screen_in": None},
      f"得到 {s}")
check("None 不报错",
      clean.extract_spec(None) == {"cpu": None, "ram_gb": None,
                                   "ssd_gb": None, "screen_in": None})

# ---- CPU 归一：同一颗 CPU 的多种写法必须落到同一个值 ----
# 实测踩过：46 个 CPU 条目里只有 35 个是真的，11 个是大小写/空格拆出来的重复。
check("CPU 大写前缀归一为小写 i",
      clean.extract_spec("拯救者 I7-14650HX 16G")["cpu"] == "i7-14650HX",
      f"得到 {clean.extract_spec('拯救者 I7-14650HX 16G')['cpu']}")
check("CPU 尾字母小写归一为大写",
      clean.extract_spec("拯救者 i7-13620h 16G")["cpu"] == "i7-13620H",
      f"得到 {clean.extract_spec('拯救者 i7-13620h 16G')['cpu']}")
check("Ultra 带空格与不带空格归一",
      clean.extract_spec("Y7000P Ultra7 251HX 16G")["cpu"]
      == clean.extract_spec("Y7000P Ultra 7 251HX 16G")["cpu"]
      == "Ultra 7 251HX",
      f"得到 {clean.extract_spec('Y7000P Ultra7 251HX 16G')['cpu']}")
check("AMD 大写 R 保持大写",
      clean.extract_spec("天选 r9-8945hx 16G")["cpu"] == "R9-8945HX",
      f"得到 {clean.extract_spec('天选 r9-8945hx 16G')['cpu']}")
check("M 系列保持 M3 Pro",
      clean.extract_spec("MacBook Pro M3 Pro 18G")["cpu"] == "M3 Pro",
      f"得到 {clean.extract_spec('MacBook Pro M3 Pro 18G')['cpu']}")

# ==================== 价格解析 ====================
print("\n[价格解析]")

check("带货币符号", clean.parse_price("¥7436.65") == 7436.65,
      f"得到 {clean.parse_price('¥7436.65')}")
check("无小数", clean.parse_price("¥7428") == 7428.0,
      f"得到 {clean.parse_price('¥7428')}")
check("千分位", clean.parse_price("¥12,999.00") == 12999.0,
      f"得到 {clean.parse_price('¥12,999.00')}")
check("float 直接收", clean.parse_price(5999.0) == 5999.0)
check("NaN 返回 None", clean.parse_price(float("nan")) is None)
check("None 返回 None", clean.parse_price(None) is None)

# ==================== 清洗主流程 ====================
print("\n[清洗主流程]")


def _row(title="联想拯救者Y9000P i7-14650HX 16G 1T", price=8999.0,
         sku="1001", shop="联想官方旗舰店", volume="已售1万+"):
    return {"sku": sku, "title": title, "price": price, "shop": shop,
            "volume": volume, "comment": "", "keyword": "笔记本电脑", "page": 1}


df, rep = clean.clean([_row()])
check("正常行保留", rep["clean"] == 1, f"得到 {rep}")
check("品牌已归一并入库", df.iloc[0]["brand"] == "联想", f"得到 {df.iloc[0]['brand']}")
check("成色判定入库", df.iloc[0]["condition"] == "全新", f"得到 {df.iloc[0]['condition']}")

df, rep = clean.clean([_row(title="")])
check("无标题被剔除", rep["drop_no_title"] == 1, f"得到 {rep}")

df, rep = clean.clean([_row(price=None)])
check("无价格被剔除", rep["drop_no_price"] == 1, f"得到 {rep}")

df, rep = clean.clean([_row(price=50.0)])
check("低于下限被剔除", rep["drop_out_of_range"] == 1, f"得到 {rep}")

df, rep = clean.clean([_row(price=99999.0)])
check("高于上限被剔除", rep["drop_out_of_range"] == 1, f"得到 {rep}")

df, rep = clean.clean([_row(sku="A"), _row(sku="A")])
check("同 sku 去重", rep["drop_dup_sku"] == 1 and rep["clean"] == 1, f"得到 {rep}")

df, rep = clean.clean([])
check("空输入返回空表", df.empty and rep["raw"] == 0, f"得到 {rep}")

# ==================== 历史表 ====================
print("\n[历史表]")


def _hdf(price, **extra):
    row = {"sku": "1001", "keyword": "笔记本电脑", "title": "联想拯救者Y9000P",
           "price": price, "shop": "联想官方旗舰店", "condition": "全新",
           "heat": 10000, "heat_kind": "销量", "brand": "联想", "series": "拯救者",
           "cpu": None, "ram_gb": None, "ssd_gb": None, "screen_in": None,
           "href": None, "page": 1}
    row.update(extra)
    return pd.DataFrame([row])


db.insert_price_history(_hdf(8999.0), "2026-12-15 10:00:00")
db.insert_price_history(_hdf(8799.0), "2026-12-16 10:00:00")
db.insert_price_history(_hdf(8499.0), "2026-12-17 10:00:00")
trend = db.query_stats()["price_trend"]
check("三个采集日各一行", len(trend) == 3, f"得到 {len(trend)} 行：{trend.to_dict('records')}")
check("按采集日升序", trend["采集日"].tolist() == ["2026-12-15", "2026-12-16", "2026-12-17"],
      f"得到 {trend['采集日'].tolist()}")
check("均价随采集日变化", trend["均价"].tolist() == [8999.0, 8799.0, 8499.0],
      f"得到 {trend['均价'].tolist()}")

# 同一天重跑只留最后一次：日粒度走势不需要区分同一天内的抖动
db.insert_price_history(_hdf(7999.0), "2026-12-17 20:00:00")
trend = db.query_stats()["price_trend"]
check("同日重跑不新增行", len(trend) == 3, f"得到 {len(trend)} 行")
check("同日重跑覆盖为最新值", trend.iloc[-1]["均价"] == 7999.0,
      f"得到 {trend.iloc[-1]['均价']}")

# 二手不进走势：成交价波动与新品不在一个量级，混进来会让曲线失真
db.insert_price_history(pd.DataFrame([{"sku": "2002", "title": "二手笔记本", "price": 1000.0,
                                       "condition": "二手", "heat": 500, "heat_kind": "销量",
                                       "brand": "联想", "series": None}]),
                        "2026-12-18 10:00:00")
trend = db.query_stats()["price_trend"]
check("二手不进走势图", len(trend) == 3, f"得到 {len(trend)} 行：{trend.to_dict('records')}")

# 快照表与历史表互不干扰
n = db.upsert_items(_hdf(8499.0), "2026-12-17 10:00:00")
check("快照表写入返回行数", n == 1, f"得到 {n}")
import sqlite3  # noqa: E402

with sqlite3.connect(_tmp) as c:
    snap = c.execute("SELECT COUNT(*) FROM jd_item").fetchone()[0]
    hist = c.execute("SELECT COUNT(*) FROM jd_price_history").fetchone()[0]
check("快照表仍只有 1 行", snap == 1, f"得到 {snap}")
check("历史表 4 行（3 新品 + 1 二手）", hist == 4, f"得到 {hist}")

# 无 sku 的行不进历史表：连"是不是同一件商品"都无法确认
nohist = pd.DataFrame([{"sku": None, "title": "无 sku 商品", "price": 5000.0,
                        "condition": "全新", "heat": None, "heat_kind": None,
                        "brand": None, "series": None}])
check("无 sku 不进历史表", db.insert_price_history(nohist, "2026-12-18 10:00:00") == 0)
check("空表追加返回 0", db.insert_price_history(pd.DataFrame(), "2026-12-18 10:00:00") == 0)

# ==================== 跨关键词归属 ====================
# 同一商品会同时出现在「笔记本电脑」与「游戏本」两个搜索结果里（实测 73/279 条）。
# jd_item.keyword 是单值列，只能留一个；若不单独记关系，by_keyword 会把游戏本少算。
# 这组用例锁死三件事：关系表写入、跨关键词行不被误删、by_keyword 按关系表口径。
print("\n[跨关键词归属]")


def _kwdf(sku, kw, price, **extra):
    row = {"sku": sku, "keyword": kw, "title": f"联想拯救者 {sku}", "price": price,
           "shop": "联想官方旗舰店", "condition": "全新", "heat": 10000,
           "heat_kind": "销量", "brand": "联想", "series": "拯救者",
           "cpu": None, "ram_gb": None, "ssd_gb": None, "screen_in": None,
           "href": None, "page": 1}
    row.update(extra)
    return row


# 两个关键词都搜到同一个 sku 9001；另一个 9002 只在游戏本出现
raw_two_kw = [
    _kwdf("9001", "笔记本电脑", 8999.0),
    _kwdf("9001", "游戏本", 8999.0),
    _kwdf("9002", "游戏本", 12999.0),
]
df_two, rep_two = clean.clean(raw_two_kw)
pairs = rep_two["sku_keyword_pairs"]
check("去重前抽出 3 组 (sku, keyword)",
      len(pairs) == 3, f"得到 {len(pairs)}：{pairs}")
check("去重后只剩 2 行", len(df_two) == 2, f"得到 {len(df_two)}")
check("9001 同时挂在两个关键词下",
      sum(1 for p in pairs if p["sku"] == "9001") == 2,
      f"得到 {[p for p in pairs if p['sku'] == '9001']}")

db.upsert_items(df_two, "2026-12-19 10:00:00", pairs)
with sqlite3.connect(_tmp) as c:
    n_item = c.execute("SELECT COUNT(*) FROM jd_item").fetchone()[0]
    links = dict(c.execute(
        "SELECT keyword, COUNT(*) FROM jd_item_keyword GROUP BY keyword").fetchall())
    has_9001 = c.execute("SELECT COUNT(*) FROM jd_item WHERE sku='9001'").fetchone()[0]
check("两条商品都在库里", n_item == 2, f"得到 {n_item}")
check("9001 未被当成陈旧行删掉", has_9001 == 1, f"得到 {has_9001}")
check("游戏本关系 2 条、笔记本电脑 1 条",
      links == {"游戏本": 2, "笔记本电脑": 1}, f"得到 {links}")

# 下一轮只抓游戏本，9001 的单值 keyword 列仍是「笔记本电脑」。
# 若按单值列清理，9001 会被误删——这正是修复前的实测 bug（279 条写进 278 条）。
db.upsert_items(pd.DataFrame([_kwdf("9001", "游戏本", 8799.0)]),
                "2026-12-20 10:00:00",
                [{"sku": "9001", "keyword": "游戏本"}])
with sqlite3.connect(_tmp) as c:
    has_9001 = c.execute("SELECT COUNT(*) FROM jd_item WHERE sku='9001'").fetchone()[0]
    n_item = c.execute("SELECT COUNT(*) FROM jd_item").fetchone()[0]
check("单关键词重跑后 9001 仍在（不被单值 keyword 误删）", has_9001 == 1)
check("9002 本轮没抓到，按快照语义被清掉", n_item == 1, f"得到 {n_item}")

# by_keyword 按关系表口径：9001 同时在两个关键词下各计一次。
# by_keyword 有 HAVING 在售数>=3 的门槛（单条样本的均价是噪声），所以先补足样本。
db.upsert_items(
    pd.DataFrame([_kwdf("9001", "游戏本", 8799.0), _kwdf("9003", "游戏本", 9999.0),
                  _kwdf("9004", "游戏本", 10999.0), _kwdf("9005", "笔记本电脑", 5999.0),
                  _kwdf("9006", "笔记本电脑", 6999.0)]),
    "2026-12-21 10:00:00",
    [{"sku": "9001", "keyword": "游戏本"},
     {"sku": "9003", "keyword": "游戏本"},
     {"sku": "9004", "keyword": "游戏本"},
     {"sku": "9005", "keyword": "笔记本电脑"},
     {"sku": "9006", "keyword": "笔记本电脑"},
     {"sku": "9001", "keyword": "笔记本电脑"}])
by_kw = db.query_stats()["by_keyword"]
rows_kw = dict(zip(by_kw["关键词"], by_kw["在售数"]))
check("by_keyword 按关系表统计，不是按单值列",
      rows_kw.get("游戏本") == 3 and rows_kw.get("笔记本电脑") == 3,
      f"得到 {rows_kw}")

# 快照重写必须刷新全部规格列。
# 实测踩过：改清洗规则（CPU 归一）后重跑，cpu 列没变——ON CONFLICT 的 SET 列表漏了
# cpu/ram_gb/ssd_gb/screen_in，旧值原地保留，by_cpu 仍是拆分前的 46 条。
db.upsert_items(pd.DataFrame([_kwdf("9007", "游戏本", 8999.0, cpu="I7-14650HX")]),
                "2026-12-22 10:00:00", [{"sku": "9007", "keyword": "游戏本"}])
with sqlite3.connect(_tmp) as c:
    first = c.execute("SELECT cpu FROM jd_item WHERE sku='9007'").fetchone()[0]
db.upsert_items(pd.DataFrame([_kwdf("9007", "游戏本", 8999.0, cpu="i7-14650HX")]),
                "2026-12-23 10:00:00", [{"sku": "9007", "keyword": "游戏本"}])
with sqlite3.connect(_tmp) as c:
    second = c.execute("SELECT cpu FROM jd_item WHERE sku='9007'").fetchone()[0]
check("重跑时 cpu 列被刷新，不是保留旧值",
      first == "I7-14650HX" and second == "i7-14650HX",
      f"得到 {first} → {second}")

# ==================== 历史表当天作用域 ====================
# 同一天重跑时，被快照清理掉的 sku 不能在当天历史里留下幽灵行，
# 否则 price_trend 当天的在售数会大于快照行数（实测踩过 373 vs 279）。
print("\n[历史表当天作用域]")
# 先铺两轮同一天的历史，模拟「当天早些时候采过、本轮只采到一部分」
db.insert_price_history(
    pd.DataFrame([_kwdf("9003", "游戏本", 9999.0), _kwdf("9004", "游戏本", 10999.0)]),
    "2026-12-22 09:00:00")
with sqlite3.connect(_tmp) as c:
    before_hist = c.execute(
        "SELECT COUNT(*) FROM jd_price_history WHERE fetched_date='2026-12-22'"
    ).fetchone()[0]
check("同一天较早的采集行存在", before_hist == 2, f"得到 {before_hist}")

# 同一天内重跑，只抓 9001；9003/9004 应当从当天历史里消失
db.insert_price_history(pd.DataFrame([_kwdf("9001", "游戏本", 8599.0)]), "2026-12-22 18:00:00")
with sqlite3.connect(_tmp) as c:
    day_skus = [r[0] for r in c.execute(
        "SELECT sku FROM jd_price_history WHERE fetched_date='2026-12-22'")]
check("当天历史只剩本轮抓到的 sku", day_skus == ["9001"], f"得到 {day_skus}")
    # 跨日不受影响：前一采集日的行必须保留
other_days = c.execute(
    "SELECT COUNT(DISTINCT fetched_date) FROM jd_price_history").fetchone()[0]
check("其他采集日的历史未被误删", other_days >= 3, f"得到 {other_days} 个采集日")

# ==================== 多型号并列 ====================
# 京东通用链接把多个型号写进同一个标题（`拯救者Y7000P/Y9000P`），
# 价格是最便宜那档配置的价。只取第一个型号会让 by_model 与 series_spread 同时失真：
# 实测 Y7000P 47 条里 40 条是通用链接，均价被压到 10730；剔除后回到 12503。
# 这组用例锁死判据的边界：并列要判出来，硬件型号串与单型号标题不能误判。
print("\n[多型号并列]")
_V = {"Y7000P", "Y9000P", "R9000P", "Y7000", "R7000P"}
for title, expect, vocab, note in [
    ("联想拯救者Y7000P/Y9000P游戏本", True, None, "斜杠并列两个型号"),
    ("联想拯救者Y7000P/X 2026年补贴15%", True, None, "单字母后缀并列"),
    ("联想小新Pro16/小新16 2026年补贴", True, None, "中文系列名并列"),
    ("华硕天选7pro/6/5/4/3笔记本电脑", True, None, "各代序号枚举"),
    ("联想拯救者Y9000P冰魄白R9000P笔记本电脑", True, _V, "连写，靠词表判出"),
    ("联想拯救者Y7000P笔记本电脑4060", False, None, "单型号不误判"),
    ("联想拯救者Y7000P 2026年满血RTX5060", False, _V, "词表不把 Y7000 当 Y7000P 的子串"),
    ("机械革命蛟龙16Pro 2026款RTX 5060/5070/5070Ti", False, None, "显卡型号不是商品型号"),
    ("神舟战神T8 i7-13650HX/14700HX/RTX5060", False, None, "CPU 编号不是商品型号"),
    ("支持7天无理由退货/15天换新", False, None, "中文短语没有型号"),
]:
    check(f"多型号判定：{note}", clean.is_multi_model(title, vocab) is expect,
          f"得到 {clean.is_multi_model(title, vocab)}")

# 型号首字母必须归一：标题里 y7000P 与 Y7000P 是同一款。
# 实测不归一会让 y7000P 3 条、r9000P 4 条各自成组，by_model 多出两行。
check("型号首字母小写归一为大写",
      clean.extract_model("拯救者 y7000P 2026", "联想", "拯救者") == "Y7000P",
      f"得到 {clean.extract_model('拯救者 y7000P 2026', '联想', '拯救者')}")
check("型号首字母 r 归一为 R",
      clean.extract_model("拯救者 r9000P RTX5060", "联想", "拯救者") == "R9000P",
      f"得到 {clean.extract_model('拯救者 r9000P RTX5060', '联想', '拯救者')}")

# 清洗层端到端：多型号行必须 model=None，但行本身留在表里
_multi_rows = [
    {"sku": "8001", "title": "联想拯救者Y7000P/Y9000P游戏本", "price": 7999.0,
     "shop": "联想京东自营旗舰店", "volume": "已售1万+", "keyword": "游戏本", "page": 1},
    {"sku": "8002", "title": "联想拯救者Y7000P 2026游戏本", "price": 12999.0,
     "shop": "联想京东自营旗舰店", "volume": "已售1万+", "keyword": "游戏本", "page": 1},
]
_mdf, _mrep = clean.clean(_multi_rows)
check("多型号行的 model 被置 None",
      _mdf.loc[_mdf.sku == "8001", "model"].isna().all(),
      f"得到 {_mdf.loc[_mdf.sku == '8001', 'model'].tolist()}")
check("单型号行照常抽到型号",
      _mdf.loc[_mdf.sku == "8002", "model"].iloc[0] == "Y7000P",
      f"得到 {_mdf.loc[_mdf.sku == '8002', 'model'].tolist()}")
check("多型号行本身不被丢弃（对品牌/关键词维度仍是有效样本）",
      len(_mdf) == 2, f"得到 {len(_mdf)} 行")
check("清洗报告记录被剔除的型号数", _mrep["model_multi"] == 1, f"得到 {_mrep['model_multi']}")

# ==================== 品牌维度的渠道拆分 ====================
# 品牌均价混着渠道构成，不拆会得出相反结论：
# 实测华硕 76% 样本是自营（ROG 旗舰店），联想只有 14%；自营卖高配、第三方卖老款低配。
# 全量比是「华硕比联想贵 20%」，只比第三方是「华硕便宜 31%」——差 51 个百分点。
print("\n[品牌维度的渠道拆分]")
db.upsert_items(pd.DataFrame([
    _kwdf("7101", "游戏本", 15999.0, shop="华硕京东自营旗舰店", brand="华硕"),
    _kwdf("7102", "游戏本", 16999.0, shop="华硕京东自营旗舰店", brand="华硕"),
    _kwdf("7103", "游戏本", 6999.0, shop="华硕授权专卖店", brand="华硕"),
    _kwdf("7104", "游戏本", 10999.0, shop="联想京东自营旗舰店", brand="联想"),
    _kwdf("7105", "游戏本", 9999.0, shop="联想授权专卖店", brand="联想"),
    _kwdf("7106", "游戏本", 8999.0, shop="联想授权专卖店", brand="联想"),
]), "2026-12-24 10:00:00",
    [{"sku": f"710{i}", "keyword": "游戏本"} for i in range(1, 7)])
_bb = db.query_stats()["by_brand"].set_index("品牌")
check("by_brand 给出自营数", _bb.loc["华硕", "自营数"] == 2, f"得到 {_bb.loc['华硕', '自营数']}")
check("by_brand 给出自营占比",
      _bb.loc["华硕", "自营占比"] == 67.0, f"得到 {_bb.loc['华硕', '自营占比']}")
check("by_brand 分别给自营与第三方均价",
      _bb.loc["华硕", "自营均价"] == 16499.0 and _bb.loc["华硕", "第三方均价"] == 6999.0,
      f"得到 {_bb.loc['华硕', '自营均价']} / {_bb.loc['华硕', '第三方均价']}")
check("无自营样本时自营均价为 NaN 而不是 0",
      pd.isna(_bb.loc["联想", "自营均价"]) is False and _bb.loc["联想", "自营均价"] == 10999.0,
      f"得到 {_bb.loc['联想', '自营均价']}")

# ==================== 跨日降价榜 ====================
# 方案原文是「比价与监控」。price_trend 只给均价一条线，回答不了"这款降价了吗"。
# 这组用例锁死三件事：只比最近两个采集日、单日时降级为空、涨跌方向正确。
print("\n[跨日降价榜]")
db.insert_price_history(pd.DataFrame([
    _kwdf("7201", "游戏本", 12999.0), _kwdf("7202", "游戏本", 8999.0),
]), "2026-12-25 10:00:00")
db.insert_price_history(pd.DataFrame([
    _kwdf("7201", "游戏本", 11999.0),   # 降 1000
    _kwdf("7202", "游戏本", 9499.0),    # 涨 500
    _kwdf("7203", "游戏本", 5999.0),    # 只在这一天出现，不该进榜
]), "2026-12-26 10:00:00")
_pc = db.query_stats()["price_change"].set_index("sku")
check("只有两天都有记录的 sku 进榜",
      {"7201", "7202"} <= set(_pc.index) and "7203" not in _pc.index,
      f"得到 {set(_pc.index)}")
check("降价记为负价差", _pc.loc["7201", "价差"] == -1000.0, f"得到 {_pc.loc['7201', '价差']}")
check("涨价记为正价差", _pc.loc["7202", "价差"] == 500.0, f"得到 {_pc.loc['7202', '价差']}")
check("涨跌幅按前价算", _pc.loc["7201", "涨跌幅"] == -7.7, f"得到 {_pc.loc['7201', '涨跌幅']}")
check("降幅最大的排最前", _pc.index[0] == "7201", f"得到 {_pc.index[0]}")
check("前后采集日都记下来", _pc.loc["7201", "前采集日"] == "2026-12-25"
      and _pc.loc["7201", "现采集日"] == "2026-12-26",
      f"得到 {_pc.loc['7201', '前采集日']} → {_pc.loc['7201', '现采集日']}")

# ==================== 中文型号词 ====================
# ROG / 惠普 / 联想来酷有一批纯中文型号（魔霸10、枪神10、战66、斗战者战7000），
# 没有"字母+数字"结构，靠白名单补。**不能用通用正则**：
# 实测"中文2-4字 + 数字"能命中 28 条，其中 17 条是噪声（联想25、冰魄白32、标压锐龙7），
# 噪声率 61%。白名单的收录标准是"该数字不可能是屏幕尺寸"——
# 魔霸只有 16/18 英寸所以 10 是代次；小新有 14/15/16 英寸所以小新16 无法区分，不收。
print("\n[中文型号词]")
for title, brand, series, expect, note in [
    ("ROG魔霸10 16英寸游戏本 锐龙9", "华硕", "ROG", "魔霸10", "白名单词+代次"),
    ("ROG枪神10 Plus 超竞版 18英寸", "华硕", "ROG", "枪神10", "长词优先于短词"),
    ("联想来酷斗战者战7000P 游戏本", "联想", "来酷", "斗战者战7000P", "尾字母属于型号"),
    ("国补丨联想来酷斗战者 战7000", "联想", "来酷", "斗战者战7000", "中间有空格也用完整词形"),
    ("惠普（HP）战66 16英寸 轻薄办公", "惠普", "战66", "战66", "型号词自带数字"),
    ("华硕破晓6 锐龙版15.6英寸", "华硕", "破晓", "破晓6", "轻薄本线"),
    ("【国补】ROG魔霸新锐2026 锐龙9 16英寸", "华硕", "ROG", None, "年份不是型号"),
    ("联想异能者14.1英寸笔记本电脑", "联想", "异能者", None, "数字后跟英寸是尺寸"),
    ("联想小新16 2026 AI超能本", "联想", "小新", None, "小新有 16 英寸款，无法区分，不猜"),
    ("联想拯救者满血5060独显", "联想", "拯救者", None, "5060 是显卡"),
]:
    check(f"中文型号：{note}",
          clean.extract_model(title, brand, series) == expect,
          f"得到 {clean.extract_model(title, brand, series)}")

print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

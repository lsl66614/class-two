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

print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

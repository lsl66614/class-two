"""
[INPUT]: 依赖 config.DSN；依赖 sqlalchemy
[OUTPUT]: 导出 init_schema()、upsert_items(df) 返回写入行数、insert_price_history(df) 返回追加行数、
          query_stats() 返回分析用聚合（含按采集日的价格走势）
[POS]: topic3_jd 的存储层。jd_item 存"当前值"（唯一键 sku 幂等覆盖），
       jd_price_history 存"每次采集的价格"（主键含 fetched_date，只追加）。
       要回答"这款降价了吗"，必须读历史表——快照表回答不了
[PROTOCOL]: 更新本头后同步检查 topic3_jd/CLAUDE.md
"""

import pandas as pd
from sqlalchemy import create_engine, text

import config

_engine = None

DDL = """
CREATE TABLE IF NOT EXISTS jd_item (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    sku         TEXT,
    keyword     TEXT NOT NULL,
    title       TEXT NOT NULL,
    price       REAL,
    shop        TEXT,
    condition   TEXT,
    heat        INTEGER,
    heat_kind   TEXT,
    brand       TEXT,
    series      TEXT,
    cpu         TEXT,
    ram_gb      INTEGER,
    ssd_gb      INTEGER,
    screen_in   REAL,
    href        TEXT,
    page        INTEGER,
    fetched_at  TEXT NOT NULL,
    UNIQUE(sku)
)
"""

DDL_FALLBACK = """
CREATE TABLE IF NOT EXISTS jd_item_nosku (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    price       REAL NOT NULL,
    keyword     TEXT,
    shop        TEXT,
    brand       TEXT,
    fetched_at  TEXT NOT NULL,
    UNIQUE(title, price)
)
"""

# 价格历史表：与 jd_item 字段有重叠，但主键多了 fetched_date。
# 为什么必须有：jd_item 主键是 sku，同一商品再次采集走 UPDATE，旧价格永久丢失——
# 于是"这款昨天 5999、今天 5699"在库里查不出来，"降价了吗/该买了吗"这类结论无从下手。
# 这里只追加不覆盖：同一 sku 每次采集各留一行，分析层才能画出价格走势。
# 只收有 sku 的行：无 sku 的行连"是不是同一件商品"都无法确认，跨日比较没有意义。
DDL_PRICE_HISTORY = """
CREATE TABLE IF NOT EXISTS jd_price_history (
    sku         TEXT    NOT NULL,
    fetched_date TEXT   NOT NULL,           -- 采集日（YYYY-MM-DD），同一天多次采集只留最后一次
    title       TEXT,
    price       REAL,
    condition   TEXT,
    heat        INTEGER,
    heat_kind   TEXT,
    brand       TEXT,
    series      TEXT,
    fetched_at  TEXT    NOT NULL,           -- 精确到秒的采集时间
    PRIMARY KEY (sku, fetched_date)
)
"""

IDX = [
    "CREATE INDEX IF NOT EXISTS idx_jd_kw ON jd_item(keyword)",
    "CREATE INDEX IF NOT EXISTS idx_jd_brand ON jd_item(brand)",
    # 走势图按采集日聚合，没索引会全表扫
    "CREATE INDEX IF NOT EXISTS idx_jph_date ON jd_price_history(fetched_date)",
]


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(config.DSN, future=True)
    return _engine


def init_schema() -> None:
    with get_engine().begin() as conn:
        conn.execute(text(DDL))
        conn.execute(text(DDL_FALLBACK))
        conn.execute(text(DDL_PRICE_HISTORY))
        for s in IDX:
            conn.execute(text(s))


def upsert_items(df: pd.DataFrame, fetched_at: str) -> int:
    if df.empty:
        return 0
    with_sku = df[df.get("sku").notna()] if "sku" in df.columns else df.iloc[0:0]
    without = df[~df.index.isin(with_sku.index)]

    n = 0
    if not with_sku.empty:
        sql = text("""
            INSERT INTO jd_item
                (sku, keyword, title, price, shop, condition, heat, heat_kind, brand,
                 series, cpu, ram_gb, ssd_gb, screen_in, href, page, fetched_at)
            VALUES
                (:sku, :keyword, :title, :price, :shop, :condition, :heat, :heat_kind, :brand,
                 :series, :cpu, :ram_gb, :ssd_gb, :screen_in, :href, :page, :fetched_at)
            ON CONFLICT(sku) DO UPDATE SET
                price=excluded.price, heat=excluded.heat,
                heat_kind=excluded.heat_kind,
                title=excluded.title, shop=excluded.shop,
                condition=excluded.condition,
                brand=excluded.brand, series=excluded.series,
                page=excluded.page, fetched_at=excluded.fetched_at
        """)
        recs = with_sku.to_dict("records")
        for r in recs:
            r["fetched_at"] = fetched_at
            r["page"] = int(r["page"]) if pd.notna(r.get("page")) else None
            for k in ("ram_gb", "ssd_gb", "heat"):
                if pd.isna(r.get(k)):
                    r[k] = None
            for k in ("heat_kind", "brand", "series", "cpu", "condition"):
                if pd.isna(r.get(k)):
                    r[k] = None
            # 新版卡片提取不出详情页链接，清洗层可能整列都不存在；SQL 需要每个绑定参数都有值
            if not r.get("href"):
                r["href"] = None
        with get_engine().begin() as conn:
            conn.execute(sql, recs)
        n += len(recs)

    if not without.empty:
        sql2 = text("""
            INSERT INTO jd_item_nosku
                (title, price, keyword, shop, brand, fetched_at)
            VALUES (:title, :price, :keyword, :shop, :brand, :fetched_at)
            ON CONFLICT(title, price) DO UPDATE SET
                shop=excluded.shop, fetched_at=excluded.fetched_at
        """)
        recs2 = without.to_dict("records")
        for r in recs2:
            r["fetched_at"] = fetched_at
            for k in ("keyword", "shop", "brand"):
                if pd.isna(r.get(k)):
                    r[k] = None
        with get_engine().begin() as conn:
            conn.execute(sql2, recs2)
        n += len(recs2)
    return n


def insert_price_history(df: pd.DataFrame, fetched_at: str) -> int:
    """把本次采集的价格追加进历史表，返回写入行数。

    与 upsert_items 的区别是**不覆盖**：主键含 fetched_date，
    不同采集日各留一行。同一天内多次采集只保留最后一次（ON CONFLICT DO UPDATE），
    这是刻意的——日粒度走势不需要区分同一天内的抖动，而精确到秒会让
    "隔天降价"的信号被同日噪声淹没。原始秒级时间仍在 fetched_at 里保留。

    只收有 sku 的行：无 sku 的行连"是不是同一件商品"都无法确认，跨日比较没有意义。
    """
    if df.empty or "sku" not in df.columns:
        return 0
    rows = df[df["sku"].notna() & df["price"].notna()].copy()
    if rows.empty:
        return 0

    fetched_date = fetched_at[:10]
    sql = text("""
        INSERT INTO jd_price_history
            (sku, fetched_date, title, price, condition, heat, heat_kind,
             brand, series, fetched_at)
        VALUES
            (:sku, :fetched_date, :title, :price, :condition, :heat, :heat_kind,
             :brand, :series, :fetched_at)
        ON CONFLICT(sku, fetched_date) DO UPDATE SET
            title=excluded.title, price=excluded.price,
            condition=excluded.condition, heat=excluded.heat,
            heat_kind=excluded.heat_kind, brand=excluded.brand,
            series=excluded.series, fetched_at=excluded.fetched_at
    """)
    recs = rows.to_dict("records")
    for r in recs:
        r["fetched_date"] = fetched_date
        r["fetched_at"] = fetched_at
        r["sku"] = str(r["sku"])
        for k in ("heat", "condition", "heat_kind", "brand", "series"):
            if pd.isna(r.get(k)):
                r[k] = None
    with get_engine().begin() as conn:
        conn.execute(sql, recs)
    return len(recs)


def query_stats() -> dict[str, pd.DataFrame]:
    """聚合。品牌/系列/CPU 三个口径**只统计全新**——
    二手混进来会把均价压掉一半以上，让"哪个品牌贵"这种结论完全失真。
    成色本身的对比单独放在 by_condition 里，需要时再看。
    """
    eng = get_engine()
    with eng.connect() as conn:
        items = pd.read_sql(text("""
            SELECT title, price, brand, series, condition, cpu,
                   ram_gb, ssd_gb, screen_in, heat, heat_kind, shop
            FROM jd_item WHERE price IS NOT NULL
        """), conn)
        new_items = items[items["condition"] == "全新"]
        by_brand = pd.read_sql(text("""
            SELECT brand AS 品牌, COUNT(*) AS 在售数,
                   ROUND(AVG(price),0) AS 均价,
                   ROUND(MIN(price),0) AS 最低, ROUND(MAX(price),0) AS 最高
            FROM jd_item WHERE brand IS NOT NULL AND condition = '全新'
            GROUP BY brand HAVING 在售数>=2 ORDER BY 均价 DESC
        """), conn)
        by_series = pd.read_sql(text("""
            SELECT brand AS 品牌, series AS 系列, COUNT(*) AS 在售数,
                   ROUND(AVG(price),0) AS 均价
            FROM jd_item WHERE series IS NOT NULL AND condition = '全新'
            GROUP BY brand, series HAVING 在售数>=2 ORDER BY 均价 DESC
        """), conn)
        by_cpu = pd.read_sql(text("""
            SELECT cpu AS CPU, COUNT(*) AS 在售数,
                   ROUND(AVG(price),0) AS 均价
            FROM jd_item WHERE cpu IS NOT NULL AND condition = '全新'
            GROUP BY cpu HAVING 在售数>=2 ORDER BY 均价 DESC
        """), conn)
        by_condition = pd.read_sql(text("""
            SELECT condition AS 成色, COUNT(*) AS 条数,
                   ROUND(AVG(price),0) AS 均价,
                   ROUND(MIN(price),0) AS 最低, ROUND(MAX(price),0) AS 最高
            FROM jd_item GROUP BY condition ORDER BY 均价 DESC
        """), conn)
        # 价格走势：按采集日聚合，只统计全新（二手成交价波动与新品不在一个量级）。
        # 只有 1 个采集日时这条查询返回 1 行，走势图画不出趋势——调用方据此降级。
        price_trend = pd.read_sql(text("""
            SELECT fetched_date AS 采集日, COUNT(*) AS 在售数,
                   ROUND(AVG(price),0) AS 均价,
                   ROUND(MIN(price),0) AS 最低, ROUND(MAX(price),0) AS 最高
            FROM jd_price_history WHERE condition = '全新' AND price IS NOT NULL
            GROUP BY fetched_date ORDER BY fetched_date
        """), conn)
    return {"items": new_items, "all_items": items, "by_brand": by_brand,
            "by_series": by_series, "by_cpu": by_cpu,
            "by_condition": by_condition, "price_trend": price_trend}

"""
[INPUT]: 依赖 config.DSN；依赖 sqlalchemy
[OUTPUT]: 导出 init_schema()、upsert_quotes(df) 返回写入行数、query_stats(engine) 提供分析用聚合
[POS]: topic2_market 的存储层。唯一键 (category, trade_date, product, place) 保证重复采集幂等
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import pandas as pd
from sqlalchemy import create_engine, text

import config

_engine = None

DDL = """
CREATE TABLE IF NOT EXISTS market_quote (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    category    TEXT NOT NULL,          -- 采集时用的品类名
    trade_date  TEXT NOT NULL,          -- 行情日期
    product     TEXT NOT NULL,          -- 具体品种，如 红富士
    place       TEXT NOT NULL,          -- 产地原文
    prov_short  TEXT,
    city        TEXT,
    county      TEXT,
    price_kg    REAL,                   -- 统一为 元/公斤
    price_raw   TEXT,                   -- 原始字符串，保留以便复核换算
    price_unit  TEXT,
    page        INTEGER,
    province_filter TEXT,               -- 抓取时用的省份筛选
    fetched_at  TEXT NOT NULL,
    UNIQUE(category, trade_date, product, place)
)
"""

IDX = [
    "CREATE INDEX IF NOT EXISTS idx_quote_cat ON market_quote(category)",
    "CREATE INDEX IF NOT EXISTS idx_quote_prov ON market_quote(prov_short)",
    "CREATE INDEX IF NOT EXISTS idx_quote_prod ON market_quote(product)",
]


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(config.DSN, future=True)
    return _engine


def init_schema() -> None:
    with get_engine().begin() as conn:
        conn.execute(text(DDL))
        for s in IDX:
            conn.execute(text(s))


def upsert_quotes(df: pd.DataFrame, fetched_at: str) -> int:
    if df.empty:
        return 0
    sql = text("""
        INSERT INTO market_quote
            (category, trade_date, product, place, prov_short, city, county,
             price_kg, price_raw, price_unit, page, province_filter, fetched_at)
        VALUES
            (:category, :trade_date, :product, :place, :prov_short, :city, :county,
             :price_kg, :price_raw, :price_unit, :page, :province_filter, :fetched_at)
        ON CONFLICT(category, trade_date, product, place) DO UPDATE SET
            price_kg=excluded.price_kg, price_raw=excluded.price_raw,
            price_unit=excluded.price_unit, prov_short=excluded.prov_short,
            city=excluded.city, county=excluded.county,
            page=excluded.page, fetched_at=excluded.fetched_at
    """)
    records = df.to_dict("records")
    for r in records:
        r["fetched_at"] = fetched_at
        r["page"] = int(r["page"]) if pd.notna(r.get("page")) else None
    with get_engine().begin() as conn:
        conn.execute(sql, records)
    return len(records)


def query_stats() -> dict[str, pd.DataFrame]:
    """返回分析所需的四个聚合结果。"""
    eng = get_engine()
    with eng.connect() as conn:
        by_prov = pd.read_sql(text("""
            SELECT prov_short AS 省份, COUNT(*) AS 条数,
                   ROUND(AVG(price_kg),2) AS 均价,
                   ROUND(MIN(price_kg),2) AS 最低, ROUND(MAX(price_kg),2) AS 最高
            FROM market_quote WHERE prov_short IS NOT NULL AND prov_short<>''
            GROUP BY prov_short HAVING 条数>=3 ORDER BY 均价 DESC
        """), conn)

        by_product = pd.read_sql(text("""
            SELECT product AS 品种, COUNT(*) AS 条数,
                   ROUND(AVG(price_kg),2) AS 均价,
                   ROUND(MIN(price_kg),2) AS 最低, ROUND(MAX(price_kg),2) AS 最高
            FROM market_quote GROUP BY product HAVING 条数>=3
            ORDER BY 均价 DESC
        """), conn)

        # prov_short 一起取出：箱线图要按省份分组，只给价格列就画不出地域差异
        all_prices = pd.read_sql(text(
            "SELECT price_kg, prov_short FROM market_quote"), conn)

        by_city = pd.read_sql(text("""
            SELECT prov_short AS 省份, city AS 城市, COUNT(*) AS 条数,
                   ROUND(AVG(price_kg),2) AS 均价
            FROM market_quote WHERE city IS NOT NULL
            GROUP BY prov_short, city HAVING 条数>=2 ORDER BY 均价 DESC
        """), conn)
    return {"by_prov": by_prov, "by_product": by_product,
            "all_prices": all_prices, "by_city": by_city}

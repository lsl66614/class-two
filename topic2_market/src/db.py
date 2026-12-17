"""
[INPUT]: 依赖 config.DSN；依赖 sqlalchemy
[OUTPUT]: 导出 init_schema()、upsert_quotes(df, fetched_at) 返回写入行数、
          insert_quote_history(df, fetched_at) 返回追加行数、count_rows()、
          query_stats(engine) 提供分析用聚合（含按采集日的价格走势与无阈值 coverage 覆盖数）
[POS]: topic2_market 的存储层。market_quote 存"当前值"（唯一键幂等覆盖），
       market_quote_history 存"每次采集的报价"（主键含 fetched_date，只追加）。
       要回答"这周苹果涨了吗"，必须读历史表——快照表回答不了。
       加列走 _MIGRATIONS 表逐条 ALTER，不重建表、不改既有主键（旧库直接可用）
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
    breed_filter TEXT,                  -- 抓取时用的品种筛选（空=全国不限品种）
    province_filter TEXT,               -- 抓取时用的省份筛选
    fetched_at  TEXT NOT NULL,
    UNIQUE(category, trade_date, product, place)
)
"""

# 报价历史表：与 market_quote 字段有重叠，但主键多了 fetched_date。
# 为什么必须有：market_quote 主键是 (category, trade_date, product, place)，
# 同一行情的再次采集走 UPDATE，旧报价永久丢失——于是"昨天报 5 元、今天报 6 元"
# 在库里查不出来，"这周涨了吗"这类结论无从下手。
# 这里只追加不覆盖：同一行情的每次采集各留一行，分析层才能画出价格走势。
#
# 注意与 trade_date 的区别：trade_date 是**行情日期**（平台标的），
# fetched_date 是**采集日期**（我们看到的）。两者可能不同（周末平台不更新行情），
# 走势按 fetched_date 分组才有意义——它回答的是"我们每天看到的价格怎么变"。
DDL_HISTORY = """
CREATE TABLE IF NOT EXISTS market_quote_history (
    category    TEXT NOT NULL,
    trade_date  TEXT NOT NULL,          -- 平台标的行情日
    product     TEXT NOT NULL,
    place       TEXT NOT NULL,
    fetched_date TEXT NOT NULL,         -- 我们的采集日（YYYY-MM-DD）
    prov_short  TEXT,
    breed_filter TEXT,                  -- 抓取时用的品种筛选
    price_kg    REAL,
    price_raw   TEXT,
    fetched_at  TEXT NOT NULL,          -- 精确到秒的采集时间
    PRIMARY KEY (category, trade_date, product, place, fetched_date)
)
"""

IDX = [
    "CREATE INDEX IF NOT EXISTS idx_quote_cat ON market_quote(category)",
    "CREATE INDEX IF NOT EXISTS idx_quote_prov ON market_quote(prov_short)",
    "CREATE INDEX IF NOT EXISTS idx_quote_prod ON market_quote(product)",
    # 走势图按采集日聚合，没索引会全表扫
    "CREATE INDEX IF NOT EXISTS idx_mqh_date ON market_quote_history(fetched_date)",
]

# 兼容迁移：老库的 market_quote 没有 breed_filter 列（2026-12-17 之前只有省份筛选）。
# 加列用 ALTER TABLE ADD COLUMN，不重建表——重建会丢掉全部历史报价，
# 而且 UNIQUE 约束一旦重建就再也无法保证幂等写入。
# 新库由 DDL 直接带这一列；老库走这里的 ALTER。
_MIGRATIONS = [
    ("market_quote", "breed_filter", "ALTER TABLE market_quote ADD COLUMN breed_filter TEXT"),
    ("market_quote_history", "breed_filter", "ALTER TABLE market_quote_history ADD COLUMN breed_filter TEXT"),
]


def _columns(conn, table: str) -> set[str]:
    rows = conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
    return {r[1] for r in rows}


def _migrate(conn) -> None:
    """老库平滑升级：缺列就补列。已有的列一律不动，数据一行不丢。"""
    for table, column, ddl in _MIGRATIONS:
        if column not in _columns(conn, table):
            conn.execute(text(ddl))


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(config.DSN, future=True)
    return _engine


def init_schema() -> None:
    with get_engine().begin() as conn:
        conn.execute(text(DDL))
        conn.execute(text(DDL_HISTORY))
        _migrate(conn)
        for s in IDX:
            conn.execute(text(s))


def upsert_quotes(df: pd.DataFrame, fetched_at: str) -> int:
    if df.empty:
        return 0
    sql = text("""
        INSERT INTO market_quote
            (category, trade_date, product, place, prov_short, city, county,
             price_kg, price_raw, price_unit, page, breed_filter, province_filter, fetched_at)
        VALUES
            (:category, :trade_date, :product, :place, :prov_short, :city, :county,
             :price_kg, :price_raw, :price_unit, :page, :breed_filter, :province_filter, :fetched_at)
        ON CONFLICT(category, trade_date, product, place) DO UPDATE SET
            price_kg=excluded.price_kg, price_raw=excluded.price_raw,
            price_unit=excluded.price_unit, prov_short=excluded.prov_short,
            city=excluded.city, county=excluded.county,
            page=excluded.page, breed_filter=excluded.breed_filter,
            fetched_at=excluded.fetched_at
    """)
    records = df.to_dict("records")
    for r in records:
        r["fetched_at"] = fetched_at
        r["page"] = int(r["page"]) if pd.notna(r.get("page")) else None
        if "breed_filter" not in r:
            r["breed_filter"] = None
    with get_engine().begin() as conn:
        conn.execute(sql, records)
    return len(records)


def insert_quote_history(df: pd.DataFrame, fetched_at: str) -> int:
    """把本次采集的报价追加进历史表，返回写入行数。

    与 upsert_quotes 的区别是**不覆盖**：主键含 fetched_date，
    不同采集日各留一行。同一天内多次采集只保留最后一次（ON CONFLICT DO UPDATE），
    这是刻意的——日粒度走势不需要区分同一天内的抖动。
    """
    if df.empty:
        return 0
    rows = df[df["price_kg"].notna()].copy()
    if rows.empty:
        return 0

    fetched_date = fetched_at[:10]
    sql = text("""
        INSERT INTO market_quote_history
            (category, trade_date, product, place, fetched_date,
             prov_short, breed_filter, price_kg, price_raw, fetched_at)
        VALUES
            (:category, :trade_date, :product, :place, :fetched_date,
             :prov_short, :breed_filter, :price_kg, :price_raw, :fetched_at)
        ON CONFLICT(category, trade_date, product, place, fetched_date) DO UPDATE SET
            prov_short=excluded.prov_short, breed_filter=excluded.breed_filter,
            price_kg=excluded.price_kg, price_raw=excluded.price_raw,
            fetched_at=excluded.fetched_at
    """)
    recs = rows.to_dict("records")
    for r in recs:
        r["fetched_date"] = fetched_date
        r["fetched_at"] = fetched_at
        if pd.isna(r.get("prov_short")):
            r["prov_short"] = None
        if "breed_filter" not in r or pd.isna(r.get("breed_filter")):
            r["breed_filter"] = None
    with get_engine().begin() as conn:
        conn.execute(sql, recs)
    return len(recs)


def count_rows() -> int:
    """库里累计报价行数。result.json 要用它报告"这次采样后总量是多少"。"""
    with get_engine().connect() as conn:
        return int(conn.execute(text("SELECT COUNT(*) FROM market_quote")).scalar() or 0)


def last_fetched_at() -> str | None:
    """库里最新一行的采集时间。离线重放用它标注"这批数据的真实来源"。

    为什么不读 result.json 的 generated_at：离线重放会把 generated_at 刷新成"刚才"，
    连续重放几次后，"继承自"就变成"继承自上一次重放"，链条与真实采集脱钩。
    表里的 fetched_at 只在真实写入时更新，是唯一不会被重放污染的来源。
    """
    with get_engine().connect() as conn:
        v = conn.execute(text("SELECT MAX(fetched_at) FROM market_quote")).scalar()
    return str(v) if v else None


def load_snapshot(limit: int | None = None) -> pd.DataFrame:
    """从快照表读回已采集的报价，供 `--offline` 跳过联网重出图。

    返回的列与 clean.clean() 的输出一致（keep_columns），
    因此可以直接喂给 upsert/analyze，不必再走一遍清洗。
    为什么从库里读而不是落一份 raw.jsonl：课题二的原始 HTML 一页 60 KB，
    而清洗后的结构化行只有 9 个字段，库里已有全部字段，再存一份 JSON 是重复。
    代价是它只保留"最后一次采集的当前值"——要看历史用 market_quote_history。
    """
    cols = ("category, trade_date, product, place, prov_short, city, county, "
            "price_kg, price_raw, price_unit, page, breed_filter, province_filter")
    sql = f"SELECT {cols} FROM market_quote ORDER BY trade_date, id"
    if limit:
        sql += f" LIMIT {int(limit)}"
    with get_engine().connect() as conn:
        return pd.read_sql(text(sql), conn)


def query_stats() -> dict[str, pd.DataFrame]:
    """返回分析所需的四个聚合结果。"""
    eng = get_engine()
    # 省份/品种的样本下限在 config 里（2026-12-17 样本量扩大后从 3 提到 5，
    # 挡掉"3 条报价就能上均价榜"的噪声省/品种）。城市保持 2：城市比省更碎。
    prov_floor, prod_floor = config.PROV_MIN_N, config.PRODUCT_MIN_N
    with eng.connect() as conn:
        # 省份聚合必须带品类（2026-12-17 升级）。
        # 库里同时有两个品类后，只按 prov_short 分组会把土豆的 1 元/公斤
        # 和苹果的 10 元/公斤算进同一个省均值——那不是地域差异，是品类差异
        # 被误报成地域差异。实测踩过：旧查询给出「内蒙古 0.99 最低」，
        # 而内蒙古库里只有土豆、没有苹果。
        by_prov = pd.read_sql(text(f"""
            SELECT category AS 品类, prov_short AS 省份, COUNT(*) AS 条数,
                   ROUND(AVG(price_kg),2) AS 均价,
                   ROUND(MIN(price_kg),2) AS 最低, ROUND(MAX(price_kg),2) AS 最高
            FROM market_quote
            WHERE prov_short IS NOT NULL AND prov_short<>'' AND price_kg IS NOT NULL
            GROUP BY category, prov_short HAVING 条数>={prov_floor}
            ORDER BY 品类, 均价 DESC
        """), conn)

        # 品种聚合同样带品类：两个品类的品种表独立，「黄心土豆」和「黄元帅」
        # 不是同一层级的东西，混在一张榜里没有可比性。
        #
        # product = category 的行要排除：那是「全国口径不筛品种」时抓到的报价，
        # 卖家自己没标品种，页面 product 就显示品类名。把它当成一个叫「苹果」的
        # 品种排进榜里，读者会以为存在这么个品种，而它的 6.71 元均价其实是
        # 全部苹果品种的混合值——既不是品种均价，又把其他品种的位次挤乱。
        by_product = pd.read_sql(text(f"""
            SELECT category AS 品类, product AS 品种, COUNT(*) AS 条数,
                   ROUND(AVG(price_kg),2) AS 均价,
                   ROUND(MIN(price_kg),2) AS 最低, ROUND(MAX(price_kg),2) AS 最高
            FROM market_quote
            WHERE price_kg IS NOT NULL AND product <> category
            GROUP BY category, product HAVING 条数>={prod_floor}
            ORDER BY 品类, 均价 DESC
        """), conn)

        # prov_short 一起取出：箱线图要按省份分组，只给价格列就画不出地域差异。
        # 品类也要取：价格区间分布必须按品类分开统计，苹果与土豆的量级差 6 倍，
        # 混在一起「0-2 元/公斤」那档全是土豆，读图的人会以为苹果也很便宜。
        all_prices = pd.read_sql(text(
            "SELECT price_kg, prov_short, category AS 品类 FROM market_quote"),
            conn)

        # 城市聚合带品类：实测 15 个城市同时有苹果与土豆的报价（山东潍坊、河北保定…）。
        # 不带品类分组时，这些城市的「均价」是两类农产品的混合值——
        # 潍坊苹果 8 元、土豆 1.2 元，混出来的数既不是苹果价也不是土豆价，
        # 却会以「潍坊 6.5 元」的形态挤进高价城市榜。城市比省份更碎，
        # 单城市单品类往往只有 1~2 条，所以品类维度必须先分再筛，不能先筛再分。
        by_city = pd.read_sql(text("""
            SELECT category AS 品类, prov_short AS 省份, city AS 城市, COUNT(*) AS 条数,
                   ROUND(AVG(price_kg),2) AS 均价
            FROM market_quote WHERE city IS NOT NULL AND price_kg IS NOT NULL
            GROUP BY category, prov_short, city HAVING 条数>=2 ORDER BY 品类, 均价 DESC
        """), conn)

        # 覆盖广度：distinct 计数，不设样本阈值。
        # 与 by_prov/by_product 榜单分开——榜单要过滤噪声，覆盖数要的是"采到了多少"。
        # 报告里"本次比基线多采了 N 个省/市/品种"用这个，不用过滤后的 len。
        coverage = pd.read_sql(text("""
            SELECT
              COUNT(DISTINCT CASE WHEN prov_short IS NOT NULL AND prov_short<>''
                                  THEN prov_short END) AS 省份,
              COUNT(DISTINCT CASE WHEN city IS NOT NULL THEN city END) AS 城市,
              COUNT(DISTINCT product) AS 品种
            FROM market_quote
        """), conn).iloc[0].to_dict()

        # 品类维度：跨品类对比的原料。苹果与土豆的品种表完全独立，
        # 只有按 category 分组才能回答"同为产地，苹果和土豆的价差结构一样吗"。
        # 样本下限用 PRODUCT_MIN_N 同档：品类下品种多，单品类 5 条以下的均值没有代表性。
        by_category = pd.read_sql(text(f"""
            SELECT category AS 品类, COUNT(*) AS 条数,
                   ROUND(AVG(price_kg),2) AS 均价,
                   ROUND(MIN(price_kg),2) AS 最低, ROUND(MAX(price_kg),2) AS 最高,
                   COUNT(DISTINCT product) AS 品种数,
                   COUNT(DISTINCT prov_short) AS 省份数
            FROM market_quote WHERE price_kg IS NOT NULL
            GROUP BY category HAVING 条数>={prod_floor} ORDER BY 均价 DESC
        """), conn)

        # 品类 × 省份：同一省份里两个品类各卖什么价。
        #
        # 只保留**两个品类都有样本**的省份，过滤在 SQL 里做（2026-12-17 修正）。
        # 旧版只写了 `HAVING 条数>=3`，注释却说"只保留两边都有样本的省份"——
        # 实际返回了 13 个单边省份（内蒙古只有土豆、四川只有苹果…），
        # 全靠 analyze 层 pivot 后的 dropna 兜底。数据本身不合规，
        # 任何直接读 by_cat_prov 的消费者（报告、导出、二次分析）都会拿到错的行。
        # 单边省份画不出对比——那只是一根柱子，不是价差。
        by_cat_prov = pd.read_sql(text("""
            WITH s AS (
                SELECT category AS 品类, prov_short AS 省份, COUNT(*) AS 条数,
                       ROUND(AVG(price_kg),2) AS 均价
                FROM market_quote
                WHERE prov_short IS NOT NULL AND prov_short<>'' AND price_kg IS NOT NULL
                GROUP BY category, prov_short HAVING 条数>=3
            )
            SELECT * FROM s
            WHERE 省份 IN (SELECT 省份 FROM s GROUP BY 省份 HAVING COUNT(DISTINCT 品类)>=2)
            ORDER BY 省份, 品类
        """), conn)

        # 价格走势：按采集日聚合。只算有省份归属的行——产地拆不出省的报价
        # 连"哪里的价格"都说不清，混进均值只会让曲线失真。
        # 只有 1 个采集日时返回 1 行，走势图画不出趋势，调用方据此降级。
        price_trend = pd.read_sql(text("""
            SELECT fetched_date AS 采集日, COUNT(*) AS 条数,
                   ROUND(AVG(price_kg),2) AS 均价,
                   ROUND(MIN(price_kg),2) AS 最低, ROUND(MAX(price_kg),2) AS 最高
            FROM market_quote_history
            WHERE prov_short IS NOT NULL AND prov_short<>'' AND price_kg IS NOT NULL
            GROUP BY fetched_date ORDER BY fetched_date
        """), conn)
    return {"by_prov": by_prov, "by_product": by_product,
            "all_prices": all_prices, "by_city": by_city,
            "by_category": by_category, "by_cat_prov": by_cat_prov,
            "coverage": coverage, "price_trend": price_trend}

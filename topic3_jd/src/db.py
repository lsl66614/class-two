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
    model       TEXT,                   -- 型号（厂商内部代号），2026-12-17 升级新增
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
    model       TEXT,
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

# 兼容迁移：老库没有 model 列（2026-12-17 升级「品牌与型号」之前只有 brand/series）。
# 用 ALTER TABLE ADD COLUMN 补列，不重建表——重建会丢全部历史价格，
# 而且 UNIQUE(sku) 约束重建后就无法保证幂等写入。
_MIGRATIONS = [
    ("jd_item", "model", "ALTER TABLE jd_item ADD COLUMN model TEXT"),
    ("jd_price_history", "model", "ALTER TABLE jd_price_history ADD COLUMN model TEXT"),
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
        conn.execute(text(DDL_FALLBACK))
        conn.execute(text(DDL_PRICE_HISTORY))
        _migrate(conn)
        for s in IDX:
            conn.execute(text(s))


def upsert_items(df: pd.DataFrame, fetched_at: str) -> int:
    """写入本轮快照，并清掉本轮没再出现的旧行。

    清理的必要性：jd_item 的语义是「当前在售快照」，不是「历史累计」。
    京东每页只返回 30~60 条且排序会变，本轮抓到的商品与上轮只部分重叠。
    若不清理，库里会同时躺着 12:35 与 16:57 两个时刻的价格，
    聚合与出图把它们当同一时刻的数据算，均价与品牌排名都会失真。
    （实测踩过：181 行里 96 行是上一轮的陈旧值。）

    作用域按 keyword：一次运行覆盖 config.KEYWORDS 里的全部关键词，
    因此只删「本轮抓过的关键词」下没再出现的行。多关键词分批采集时，
    不会误删另一个关键词上一轮的成果。
    历史表的追加语义不受影响——那里就是要留每一次采集。
    """
    if df.empty:
        return 0
    with_sku = df[df.get("sku").notna()] if "sku" in df.columns else df.iloc[0:0]
    without = df[~df.index.isin(with_sku.index)]

    n = 0
    if not with_sku.empty:
        sql = text("""
            INSERT INTO jd_item
                (sku, keyword, title, price, shop, condition, heat, heat_kind, brand,
                 series, model, cpu, ram_gb, ssd_gb, screen_in, href, page, fetched_at)
            VALUES
                (:sku, :keyword, :title, :price, :shop, :condition, :heat, :heat_kind, :brand,
                 :series, :model, :cpu, :ram_gb, :ssd_gb, :screen_in, :href, :page, :fetched_at)
            ON CONFLICT(sku) DO UPDATE SET
                price=excluded.price, heat=excluded.heat,
                heat_kind=excluded.heat_kind,
                title=excluded.title, shop=excluded.shop,
                condition=excluded.condition,
                brand=excluded.brand, series=excluded.series,
                model=excluded.model,
                page=excluded.page, fetched_at=excluded.fetched_at
        """)
        recs = with_sku.to_dict("records")
        for r in recs:
            r["fetched_at"] = fetched_at
            r["page"] = int(r["page"]) if pd.notna(r.get("page")) else None
            for k in ("ram_gb", "ssd_gb", "heat"):
                if pd.isna(r.get(k)):
                    r[k] = None
            for k in ("heat_kind", "brand", "series", "model", "cpu", "condition"):
                if pd.isna(r.get(k)):
                    r[k] = None
            # 新版卡片提取不出详情页链接，清洗层可能整列都不存在；SQL 需要每个绑定参数都有值
            if not r.get("href"):
                r["href"] = None
        with get_engine().begin() as conn:
            conn.execute(sql, recs)
            _purge_stale(conn, with_sku, "jd_item", "sku")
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
            _purge_stale(conn, without, "jd_item_nosku", "title")
        n += len(recs2)
    return n


def _purge_stale(conn, fresh: pd.DataFrame, table: str, key_col: str) -> int:
    """删掉本表里「本轮抓过的关键词」下、但本轮没再出现的行。

    只按 keyword 圈定范围：多关键词分批采集时，不会误删别的关键词上一轮的行。
    先删后查的方式（DELETE ... WHERE keyword IN (...) AND key NOT IN (...)）
    在行数上千时会撞 SQLite 的参数上限，因此按关键词逐个处理，
    每批只在 key 数量上受限，而一次采集的 key 不会超过几百条。
    """
    if fresh.empty or "keyword" not in fresh.columns:
        return 0
    purged = 0
    for kw, grp in fresh.groupby("keyword"):
        keys = [str(k) for k in grp[key_col].dropna().tolist()]
        if not keys:
            continue
        # 无 sku 兜底表的唯一键是 (title, price)，按 title 清理会把同标题不同价的行误删，
        # 因此那里只按「本轮出现过的 title」保活，不追求精确到价
        placeholders = ", ".join(f":k{i}" for i in range(len(keys)))
        params = {f"k{i}": k for i, k in enumerate(keys)}
        params["kw"] = kw
        cur = conn.execute(text(
            f"DELETE FROM {table} WHERE keyword = :kw AND {key_col} NOT IN ({placeholders})"
        ), params)
        purged += cur.rowcount or 0
    return purged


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
             brand, series, model, fetched_at)
        VALUES
            (:sku, :fetched_date, :title, :price, :condition, :heat, :heat_kind,
             :brand, :series, :model, :fetched_at)
        ON CONFLICT(sku, fetched_date) DO UPDATE SET
            title=excluded.title, price=excluded.price,
            condition=excluded.condition, heat=excluded.heat,
            heat_kind=excluded.heat_kind, brand=excluded.brand,
            series=excluded.series, model=excluded.model,
            fetched_at=excluded.fetched_at
    """)
    recs = rows.to_dict("records")
    for r in recs:
        r["fetched_date"] = fetched_date
        r["fetched_at"] = fetched_at
        r["sku"] = str(r["sku"])
        for k in ("heat", "condition", "heat_kind", "brand", "series", "model"):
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
        # 型号维度（2026-12-17 升级）：方案原文要求「品牌与型号」。
        # 系列是产品线（拯救者），型号才是具体款（Y7000P）。同系列不同型号的价差
        # 正是"哪款值得买"的答案——这条聚合是 value_top 之外最有决策价值的表。
        by_model = pd.read_sql(text("""
            SELECT brand AS 品牌, series AS 系列, model AS 型号,
                   COUNT(*) AS 在售数,
                   ROUND(AVG(price),0) AS 均价,
                   ROUND(MIN(price),0) AS 最低, ROUND(MAX(price),0) AS 最高
            FROM jd_item WHERE model IS NOT NULL AND condition = '全新'
            GROUP BY brand, series, model HAVING 在售数>=2
            ORDER BY 均价 DESC
        """), conn)
        # 同系列内价差：回答「同一产品线里最贵和最便宜差多少」。
        # 只保留该系列有 ≥2 个不同型号、且总样本 ≥3 的，否则"价差"是同一个型号的抖动。
        series_spread = pd.read_sql(text("""
            SELECT brand AS 品牌, series AS 系列,
                   COUNT(*) AS 在售数,
                   COUNT(DISTINCT model) AS 型号数,
                   ROUND(MAX(price) - MIN(price), 0) AS 价差,
                   ROUND(MIN(price),0) AS 最低, ROUND(MAX(price),0) AS 最高
            FROM jd_item WHERE series IS NOT NULL AND model IS NOT NULL
                  AND condition = '全新'
            GROUP BY brand, series
            HAVING 型号数>=2 AND 在售数>=3
            ORDER BY 价差 DESC
        """), conn)
        # 关键词维度：两个关键词（笔记本电脑 / 游戏本）的价格结构对比。
        # 这是 2026-12-17 扩关键词后新增——单词时代这张表只有一行，没有意义。
        by_keyword = pd.read_sql(text("""
            SELECT keyword AS 关键词, COUNT(*) AS 在售数,
                   ROUND(AVG(price),0) AS 均价,
                   ROUND(MIN(price),0) AS 最低, ROUND(MAX(price),0) AS 最高
            FROM jd_item WHERE condition = '全新' AND price IS NOT NULL
            GROUP BY keyword HAVING 在售数>=3 ORDER BY 均价 DESC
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
            "by_model": by_model, "series_spread": series_spread,
            "by_keyword": by_keyword,
            "by_condition": by_condition, "price_trend": price_trend}

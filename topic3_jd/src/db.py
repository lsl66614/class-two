"""
[INPUT]: 依赖 config.DSN；依赖 sqlalchemy
[OUTPUT]: 导出 init_schema()、upsert_items(df, fetched_at, keyword_pairs=None) 返回写入行数、
          insert_price_history(df) 返回追加行数、
          query_stats() 返回分析用聚合（by_brand 带渠道拆分、price_trend 按采集日均价、
          price_change 按 sku 的跨日价差）
[POS]: topic3_jd 的存储层。jd_item 存"当前值"（唯一键 sku 幂等覆盖），
       jd_price_history 存"每次采集的价格"（主键含 fetched_date，只追加）。
       jd_item_keyword 存 sku↔关键词的多对多关系——同一商品会同时出现在多个搜索结果里，
       单值列表达不了，用它做 by_keyword 的聚合口径。
       要回答"这款降价了吗"，必须读历史表——快照表回答不了
[PROTOCOL]: 更新本头后同步检查 topic3_jd/CLAUDE.md
"""

import pandas as pd
from sqlalchemy import bindparam, create_engine, text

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

# sku ↔ 关键词 的多对多关系。
# 为什么必须单独一张表：同一个商品会同时出现在「笔记本电脑」与「游戏本」两个搜索结果里
# （实测 73/279 条重叠）。jd_item.keyword 是单值列，去重时只能保留首次命中的关键词，
# 结果是 73 个游戏本商品被记成笔记本电脑，by_keyword 里游戏本少算 74 条。
# 单值列表达不了「一个商品属于两个搜索结果」，这是数据模型问题，不是采集问题。
# 主键 (sku, keyword) 保证同一组合只存一行；每次采集按 keyword 全量替换，不累计历史。
DDL_ITEM_KEYWORD = """
CREATE TABLE IF NOT EXISTS jd_item_keyword (
    sku         TEXT NOT NULL,
    keyword     TEXT NOT NULL,
    fetched_at  TEXT NOT NULL,
    PRIMARY KEY (sku, keyword)
)
"""

IDX = [
    "CREATE INDEX IF NOT EXISTS idx_jd_kw ON jd_item(keyword)",
    "CREATE INDEX IF NOT EXISTS idx_jd_brand ON jd_item(brand)",
    # 走势图按采集日聚合，没索引会全表扫
    "CREATE INDEX IF NOT EXISTS idx_jph_date ON jd_price_history(fetched_date)",
    # by_keyword 按关键词分组连表，keyword 侧要索引
    "CREATE INDEX IF NOT EXISTS idx_jik_kw ON jd_item_keyword(keyword)",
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
        conn.execute(text(DDL_ITEM_KEYWORD))
        _migrate(conn)
        for s in IDX:
            conn.execute(text(s))


def upsert_items(df: pd.DataFrame, fetched_at: str, keyword_pairs=None) -> int:
    """写入本轮快照，并清掉本轮没再出现的旧行。

    清理的必要性：jd_item 的语义是「当前在售快照」，不是「历史累计」。
    京东每页只返回 30~60 条且排序会变，本轮抓到的商品与上轮只部分重叠。
    若不清理，库里会同时躺着 12:35 与 16:57 两个时刻的价格，
    聚合与出图把它们当同一时刻的数据算，均价与品牌排名都会失真。
    （实测踩过：181 行里 96 行是上一轮的陈旧值。）

    keyword_pairs 是清洗层在去重前抽出的 (sku, keyword) 全组合。必须传它：
    df 已经按 sku 去过重，同一个商品的第二个关键词归属不在 df 里。
    不传就退化为「按 df 里的单值 keyword 建关系」，跨关键词商品的归属会丢。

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
                cpu=excluded.cpu, ram_gb=excluded.ram_gb,
                ssd_gb=excluded.ssd_gb, screen_in=excluded.screen_in,
                keyword=excluded.keyword,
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
            # 关键词关系先写入再清理：清理判据是「这个 sku 还有没有关键词归属」，
            # 不是「它的单值 keyword 列在不在本轮列表里」。后者会把跨关键词的商品误删——
            # 实测 73 条同时出现在两个搜索结果的商品，被记成先命中的关键词后，
            # 后一个关键词的清理会把它当陈旧行删掉。
            # 优先用 keyword_pairs（去重前的全组合），缺省才退回 df 里的单值 keyword。
            _replace_keyword_links(conn, with_sku, fetched_at, keyword_pairs)
            _purge_orphans(conn)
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


def _replace_keyword_links(conn, fresh: pd.DataFrame, fetched_at: str, pairs=None) -> int:
    """按关键词全量替换 sku↔关键词 关系，返回写入行数。

    为什么是「全量替换」而不是「追加」：这张表回答的是「本轮每个关键词搜到了哪些商品」。
    京东每页排序会变，上一轮的归属不一定还成立；追加会让关键词的样本量只增不减，
    与 jd_item 的「当前快照」语义打架。因此按本轮抓过的关键词先删后插。

    为什么必须按 (sku, keyword) 存而不是给 jd_item 加列：
    同一商品会同时出现在「笔记本电脑」与「游戏本」下（实测 73/279 条）。
    单值列只能留一个，by_keyword 的样本量必然少算。

    pairs 是去重前的全组合；fresh 已按 sku 去过重，只用它会丢掉第二个关键词归属。
    """
    if pairs:
        df_pairs = pd.DataFrame(pairs)
    elif not fresh.empty and "keyword" in fresh.columns:
        df_pairs = fresh[["sku", "keyword"]].dropna()
    else:
        return 0
    if df_pairs.empty:
        return 0

    df_pairs = (df_pairs.assign(sku=lambda d: d["sku"].astype(str))
                .drop_duplicates(subset=["sku", "keyword"]))
    keywords = [k for k in df_pairs["keyword"].dropna().unique().tolist()]
    if not keywords:
        return 0
    # 先清掉本轮抓过的这些关键词的旧关系，再整体写入
    conn.execute(text("DELETE FROM jd_item_keyword WHERE keyword IN :kws").bindparams(
        bindparam("kws", expanding=True)), {"kws": keywords})

    recs = [{"sku": r.sku, "keyword": r.keyword, "fetched_at": fetched_at}
            for r in df_pairs.itertuples(index=False)]
    conn.execute(text("""
        INSERT INTO jd_item_keyword (sku, keyword, fetched_at)
        VALUES (:sku, :keyword, :fetched_at)
        ON CONFLICT(sku, keyword) DO UPDATE SET fetched_at=excluded.fetched_at
    """), recs)
    return len(recs)


def _purge_orphans(conn) -> int:
    """删掉 jd_item 里已经不属于任何关键词的商品（快照语义的收尾）。

    判据用 NOT EXISTS 而不是「keyword 列不在本轮列表」：后者对跨关键词商品是错的——
    一个商品可能本轮只被「游戏本」搜到、而单值 keyword 列还写着「笔记本电脑」，
    按单值列判断会把它误删。实测踩过：279 条写进 278 条，丢的那条正是跨关键词商品。
    """
    cur = conn.execute(text("""
        DELETE FROM jd_item
        WHERE sku IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM jd_item_keyword k WHERE k.sku = jd_item.sku)
    """))
    return cur.rowcount or 0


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

    「只保留最后一次」必须是**整天作用域**，不能只对同一 sku 生效：
    当天早些时候采到的 sku 若在本轮被快照清理掉，它的旧行会留在当天历史里，
    走势图当天的在售数就会大于快照行数。实测踩过：快照 279 行、当天历史 373 行，
    多出的 94 行全是前几轮的幽灵行，price_trend 的均价与条数一起失真。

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
        # 整天作用域收尾：本轮没再出现的 sku，其当天旧行一并删掉。
        # 不删的话"同一天只留最后一次采集"只对同 sku 成立，被快照清掉的 sku
        # 会以幽灵行形式留在当天历史里，走势图当天的在售数大于快照行数。
        _purge_history_day(conn, fetched_date, recs)
    return len(recs)


def _purge_history_day(conn, fetched_date: str, recs: list[dict]) -> int:
    """删掉某采集日里本轮没再出现的 sku 行。

    只在同一天内生效：不同采集日各留一行是历史表的核心语义，绝不能跨日删。
    分块是因为 SQLite 的绑定参数上限（默认 999），一次采集可能上千条。
    """
    if not recs:
        return 0
    skus = [r["sku"] for r in recs]
    purged = 0
    for i in range(0, len(skus), 500):
        chunk = skus[i:i + 500]
        placeholders = ", ".join(f":s{j}" for j in range(len(chunk)))
        params = {f"s{j}": s for j, s in enumerate(chunk)}
        params["d"] = fetched_date
        cur = conn.execute(text(
            f"DELETE FROM jd_price_history WHERE fetched_date = :d "
            f"AND sku NOT IN ({placeholders})"
        ), params)
        purged += cur.rowcount or 0
    return purged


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
        # 品牌维度必须同时给渠道构成，否则排名是渠道假象。
        # 实测：华硕 21 条里 16 条是 ROG 京东自营旗舰店（76% 自营），联想 208 条里只有 29 条自营（14%）。
        # 自营店卖的是高配（ROG 枪神 33499、Y9000P 至尊版 48999），第三方卖的是老款低配。
        # 直接比全量均价会得出「华硕比联想贵 20%」，只比第三方则是「华硕比联想便宜 31%」——
        # 两个结论差 51 个百分点，全靠渠道构成翻转。不拆渠道，这个排名没有决策价值。
        #
        # 自营判据是店铺名含「自营」，不是店铺名等于某个固定串：京东自营旗舰店有
        # 「联想京东自营旗舰店」「ROG京东自营旗舰店」「Apple产品京东自营旗舰店」等多种命名。
        by_brand = pd.read_sql(text("""
            SELECT brand AS 品牌, COUNT(*) AS 在售数,
                   ROUND(AVG(price),0) AS 均价,
                   ROUND(MIN(price),0) AS 最低, ROUND(MAX(price),0) AS 最高,
                   SUM(CASE WHEN shop LIKE '%自营%' THEN 1 ELSE 0 END) AS 自营数,
                   ROUND(AVG(CASE WHEN shop LIKE '%自营%' THEN price END),0) AS 自营均价,
                   ROUND(AVG(CASE WHEN shop NOT LIKE '%自营%' THEN price END),0) AS 第三方均价,
                   ROUND(100.0 * SUM(CASE WHEN shop LIKE '%自营%' THEN 1 ELSE 0 END)
                         / COUNT(*), 0) AS 自营占比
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
        # 口径来自 jd_item_keyword 而不是 jd_item.keyword：同一商品会同时属于两个搜索结果
        # （实测 73/279 条），单值列只能留一个，按它分组会让游戏本少算 74 条。
        # 这里一个 sku 在两个关键词下各计一次——这正是"该关键词搜到了它"的正确含义。
        by_keyword = pd.read_sql(text("""
            SELECT k.keyword AS 关键词, COUNT(*) AS 在售数,
                   ROUND(AVG(i.price),0) AS 均价,
                   ROUND(MIN(i.price),0) AS 最低, ROUND(MAX(i.price),0) AS 最高
            FROM jd_item_keyword k JOIN jd_item i ON i.sku = k.sku
            WHERE i.condition = '全新' AND i.price IS NOT NULL
            GROUP BY k.keyword HAVING 在售数>=3 ORDER BY 均价 DESC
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
        # 按 sku 的跨日价差（2026-12-17 补）：方案写的是「比价与监控」，
        # 但此前只有比价——price_trend 只给均价一条线，回答不了"这款降价了吗"。
        # 历史表建好了却只用来画均价线，等于把最有决策价值的一列空着。
        #
        # 只取**最近两个采集日**：跨多日比较会被中间断采污染（某天没采到就是缺失，
        # 不是价格变了）。用窗口函数取每 sku 最后两条，再自连接算差。
        # 同日重跑只留一行（主键保证），所以这里的两条一定是两个不同采集日。
        price_change = pd.read_sql(text("""
            WITH ranked AS (
                SELECT sku, title, price, fetched_date,
                       ROW_NUMBER() OVER (PARTITION BY sku ORDER BY fetched_date DESC) AS rn
                FROM jd_price_history
                WHERE condition = '全新' AND price IS NOT NULL
            ),
            last2 AS (
                SELECT sku, title,
                       MAX(CASE WHEN rn = 1 THEN price END) AS 现价,
                       MAX(CASE WHEN rn = 2 THEN price END) AS 前价,
                       MAX(CASE WHEN rn = 1 THEN fetched_date END) AS 现采集日,
                       MAX(CASE WHEN rn = 2 THEN fetched_date END) AS 前采集日
                FROM ranked WHERE rn <= 2 GROUP BY sku
            )
            SELECT sku AS sku, title AS 标题, 前价, 现价,
                   ROUND(现价 - 前价, 0) AS 价差,
                   ROUND(100.0 * (现价 - 前价) / 前价, 1) AS 涨跌幅,
                   前采集日, 现采集日
            FROM last2
            WHERE 前价 IS NOT NULL AND 现价 IS NOT NULL
            ORDER BY 价差 ASC
        """), conn)
    return {"items": new_items, "all_items": items, "by_brand": by_brand,
            "by_series": by_series, "by_cpu": by_cpu,
            "by_model": by_model, "series_spread": series_spread,
            "by_keyword": by_keyword,
            "by_condition": by_condition, "price_trend": price_trend,
            "price_change": price_change}

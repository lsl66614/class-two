"""
[INPUT]: 依赖 config.DSN；依赖 sqlalchemy 的 create_engine/text
[OUTPUT]: 导出 get_engine()、init_schema()、upsert_forecast()、insert_forecast_history()、
          insert_observation()、prune_observation()、load_forecast()、last_fetched_at()
[POS]: topic1_weather 的存储层。表结构由本文件的 DDL 定义，pipeline 只调用函数不写 SQL；
       forecast_daily 存最新快照（覆盖写），forecast_history 存每次采集的追加历史（不覆盖）
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import json

from sqlalchemy import bindparam, create_engine, text

import config

_engine = None

DDL_FORECAST = """
CREATE TABLE IF NOT EXISTS forecast_daily (
    station_id  TEXT    NOT NULL,
    city        TEXT,
    forecast_date TEXT  NOT NULL,          -- 2026-12-16
    high_temp   INTEGER,                    -- 白天最高，摄氏度
    low_temp    INTEGER,                    -- 夜间最低
    day_text    TEXT,                       -- 白天天气现象，如 多云
    night_text  TEXT,
    day_wind    TEXT,                       -- 风向 + 风力，如 南风3级
    night_wind  TEXT,
    fetched_at  TEXT    NOT NULL,           -- 本次采集时间，便于回溯"哪天报的"
    PRIMARY KEY (station_id, forecast_date)
)
"""

# 历史预报表：与 forecast_daily 字段相同，但主键多了 fetched_date。
# 为什么必须有这张表：forecast_daily 主键是 (station_id, forecast_date)，同一目标日
# 被再次预报时走 UPDATE，旧记录永久丢失——于是"昨天报今天 2℃，今天改口说 5℃"
# 这件事在库里查不出来，预报准确率与漂移分析全部无从下手。
# 这里只追加不覆盖：同一目标日的每次预报各留一行，分析层才能看出预报怎么演进。
#
# fetched_date 存的是**采集时次**（YYYY-MM-DD HH:MM），不是采集日。
# 原先只精确到日，导致同一天 07:00 与 19:00 两次采集共用主键，后一次把前一次
# UPDATE 掉——实测 12-17 的 02:52 那次采集就是这样丢的，7 天预报只剩 18:41 的版本，
# 漂移分析永远凑不齐两个版本。精确到分钟之后，同一天两次采集各留一行。
# 日粒度需求用 substr(fetched_date, 1, 10) 取，不必另存一列。
DDL_FORECAST_HISTORY = """
CREATE TABLE IF NOT EXISTS forecast_history (
    station_id    TEXT NOT NULL,
    city          TEXT,
    forecast_date TEXT NOT NULL,            -- 被预报的那一天
    fetched_date  TEXT NOT NULL,            -- 哪次采集做出的预报（YYYY-MM-DD HH:MM）
    lead_days     INTEGER,                  -- 提前几天报的 = forecast_date - 采集日
    high_temp     INTEGER,
    low_temp      INTEGER,
    day_text      TEXT,
    night_text    TEXT,
    day_wind      TEXT,
    night_wind    TEXT,
    fetched_at    TEXT NOT NULL,            -- 精确到秒的采集时间
    -- 数据来源：live = 真实采集，demo = seed_drift_demo.py 注入的演示数据。
    -- 必须能区分：演示数据混进真实数据而无法识别，等于伪造实验记录。
    source        TEXT NOT NULL DEFAULT 'live',
    PRIMARY KEY (station_id, forecast_date, fetched_date)
)
"""

DDL_OBS = """
CREATE TABLE IF NOT EXISTS observation (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id  TEXT NOT NULL,
    obs_time    TEXT,                       -- 接口 lastUpdate
    temperature REAL,
    humidity    REAL,
    pressure    REAL,
    wind_text   TEXT,
    alarm_json  TEXT,                       -- 预警数组原文，可能为空
    fetched_at  TEXT NOT NULL
)
"""

# 观测去重索引。接口的 lastUpdate 每 5 分钟才更新一次，而 pipeline 每跑一次就插一行，
# 同一时窗内的多次运行会留下"温度相同、时刻相同"的重复行。唯一索引让重复插入直接跳过。
DDL_OBS_UNIQUE = """
CREATE UNIQUE INDEX IF NOT EXISTS uq_obs_station_time
ON observation (station_id, obs_time)
"""


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(config.DSN, future=True)
    return _engine


def init_schema() -> None:
    with get_engine().begin() as conn:
        conn.execute(text(DDL_FORECAST))
        _migrate_history_to_slot(conn)
        conn.execute(text(DDL_FORECAST_HISTORY))
        conn.execute(text(DDL_OBS))
        # 顺序不能反：先删历史重复行，再建唯一索引。
        # 反过来索引会因为现存重复直接报 UNIQUE constraint failed。
        _dedupe_observation(conn)
        conn.execute(text(DDL_OBS_UNIQUE))
        # 分析层按"目标日 + 采集日"扫历史，没索引会全表扫
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_fh_date "
            "ON forecast_history (station_id, forecast_date)"))


def _migrate_history_to_slot(conn) -> None:
    """把旧版 forecast_history 升级到当前结构（采集时次 + source 列）。

    两次结构变更合并处理：
      1. fetched_date 从"只到日"改为"采集时次"（YYYY-MM-DD HH:MM）；
      2. 新增 source 列区分 live / demo。

    迁移必须发生在建表 DDL 之前——表已存在时 CREATE TABLE IF NOT EXISTS 什么都不做，
    旧主键会一直留着，同一天两次采集照样互相覆盖。

    迁移依据 fetched_at（精确到秒）：把它的 HH:MM 拼到 fetched_date 后面。
    旧数据一律标 source='live'：它们都是真实采集来的，只有 seed 脚本才写 demo。
    """
    cols = [r[1] for r in conn.execute(
        text("PRAGMA table_info(forecast_history)")).fetchall()]
    if not cols:
        return                                  # 表还不存在，无需迁移

    has_source = "source" in cols
    old_format = conn.execute(text(
        "SELECT COUNT(*) FROM forecast_history "
        "WHERE fetched_date NOT LIKE '% %'")).scalar()
    if has_source and old_format == 0:
        return                                  # 已是当前结构，无事可做

    # 重建表：SQLite 不能改主键、也不能在表中间加带默认值的 NOT NULL 列，
    # 统一走新建 + 搬数据 + 换名。
    conn.execute(text("ALTER TABLE forecast_history RENAME TO forecast_history_old"))
    conn.execute(text(DDL_FORECAST_HISTORY))
    # 旧表没有 source 列时补 'live'；有则沿用原值（防止把已标记的 demo 洗成 live）
    src_expr = "COALESCE(source, 'live')" if has_source else "'live'"
    # fetched_at 缺失或格式不对时退回当日 00:00，保证主键唯一且不丢行
    conn.execute(text(f"""
        INSERT OR REPLACE INTO forecast_history
            (station_id, city, forecast_date, fetched_date, lead_days,
             high_temp, low_temp, day_text, night_text, day_wind, night_wind,
             fetched_at, source)
        SELECT station_id, city, forecast_date,
               CASE
                   WHEN fetched_at IS NOT NULL AND length(fetched_at) >= 16
                        AND fetched_at LIKE '% %'
                   THEN substr(fetched_at, 1, 10) || ' ' || substr(fetched_at, 12, 5)
                   ELSE fetched_date || ' 00:00'
               END,
               lead_days, high_temp, low_temp, day_text, night_text,
               day_wind, night_wind,
               COALESCE(fetched_at, fetched_date || ' 00:00:00'),
               {src_expr}
        FROM forecast_history_old
    """))
    conn.execute(text("DROP TABLE forecast_history_old"))


def _dedupe_observation(conn) -> None:
    """清掉 observation 的历史重复行，为唯一索引让路。

    保留每组 (station_id, obs_time) 中 id 最大的一条——那是最新采集的。
    无重复时 DELETE 影响 0 行，代价是一次全表扫（观测表最多 2000 行，可忽略）。
    """
    conn.execute(text("""
        DELETE FROM observation
        WHERE id NOT IN (
            SELECT MAX(id) FROM observation GROUP BY station_id, obs_time
        )
    """))


def upsert_forecast(rows: list[dict]) -> int:
    """按 (station_id, forecast_date) 幂等写入，返回写入行数。

    同时删除不在本次批次里的旧行：forecast_daily 的语义是"最新一次预报的快照"，
    不是"历次预报的并集"。原实现只做 ON CONFLICT DO UPDATE，接口只返回 7 天，
    昨天预报里那个已过去的日期永远留在表里——表里会积累 8、9、10 行，
    而 main 用的是内存 df 所以看不出问题，一旦有离线重跑或报告层读这张表，
    过期行立刻污染分析。
    """
    if not rows:
        return 0
    station = rows[0].get("station_id")
    dates = [r["forecast_date"] for r in rows]
    sql = text("""
        INSERT INTO forecast_daily
            (station_id, city, forecast_date, high_temp, low_temp,
             day_text, night_text, day_wind, night_wind, fetched_at)
        VALUES
            (:station_id, :city, :forecast_date, :high_temp, :low_temp,
             :day_text, :night_text, :day_wind, :night_wind, :fetched_at)
        ON CONFLICT(station_id, forecast_date) DO UPDATE SET
            city=excluded.city, high_temp=excluded.high_temp,
            low_temp=excluded.low_temp, day_text=excluded.day_text,
            night_text=excluded.night_text, day_wind=excluded.day_wind,
            night_wind=excluded.night_wind, fetched_at=excluded.fetched_at
    """)
    # 用 notin_ 而不是拼字符串：日期来自接口，不拼进 SQL
    with get_engine().begin() as conn:
        conn.execute(sql, rows)
        conn.execute(
            text("DELETE FROM forecast_daily "
                 "WHERE station_id = :station AND forecast_date NOT IN :dates")
            .bindparams(bindparam("dates", expanding=True)),
            {"station": station, "dates": dates})
    return len(rows)


def insert_forecast_history(rows: list[dict]) -> int:
    """把本次采集的 7 天预报追加进历史表，返回写入行数。

    与 upsert_forecast 的区别是**不覆盖**：主键含 fetched_date（采集时次），
    同一天 07:00 与 19:00 两次采集各留一行。
    原先 fetched_date 只精确到日，同一天两次采集共用主键、后一次 UPDATE 掉前一次，
    实测把 12-17 02:52 那次采集整个覆盖掉了——漂移分析永远凑不齐两个版本。
    原始秒级时间仍在 fetched_at 里保留。

    source 缺省 'live'：只有 seed 脚本显式传 'demo'，真实采集永远不传。
    """
    if not rows:
        return 0
    sql = text("""
        INSERT INTO forecast_history
            (station_id, city, forecast_date, fetched_date, lead_days,
             high_temp, low_temp, day_text, night_text, day_wind, night_wind,
             fetched_at, source)
        VALUES
            (:station_id, :city, :forecast_date, :fetched_date, :lead_days,
             :high_temp, :low_temp, :day_text, :night_text, :day_wind, :night_wind,
             :fetched_at, :source)
        ON CONFLICT(station_id, forecast_date, fetched_date) DO UPDATE SET
            city=excluded.city, lead_days=excluded.lead_days,
            high_temp=excluded.high_temp, low_temp=excluded.low_temp,
            day_text=excluded.day_text, night_text=excluded.night_text,
            day_wind=excluded.day_wind, night_wind=excluded.night_wind,
            fetched_at=excluded.fetched_at, source=excluded.source
    """)
    payload = [{**r, "source": r.get("source") or "live"} for r in rows]
    with get_engine().begin() as conn:
        conn.execute(sql, payload)
    return len(payload)


def insert_observation(row: dict) -> None:
    """插入实时观测。同一 (station_id, obs_time) 已存在时静默跳过——
    接口 5 分钟才更新一次 lastUpdate，短时间内重复采集是正常现象，不是错误。"""
    sql = text("""
        INSERT INTO observation
            (station_id, obs_time, temperature, humidity, pressure,
             wind_text, alarm_json, fetched_at)
        VALUES
            (:station_id, :obs_time, :temperature, :humidity, :pressure,
             :wind_text, :alarm_json, :fetched_at)
        ON CONFLICT(station_id, obs_time) DO NOTHING
    """)
    row = dict(row)
    row["alarm_json"] = json.dumps(row.get("alarm_json") or [], ensure_ascii=False)
    with get_engine().begin() as conn:
        conn.execute(sql, row)


def prune_observation(station: str, keep: int = config.OBS_KEEP_ROWS) -> int:
    """只保留最近 keep 条实时观测，返回删除行数。

    为什么要清：scheduler 每天跑 2 次，每次插 1 行，一年 730 行——
    单看不多，但这类"高频观测 + 只增不删"的表是数据库膨胀的典型来源，
    而且观测数据只对"最近天气怎么样"有意义，历史价值远低于预报历史。
    按条数而不是按天数保留：采集频率改了也不会失控。
    """
    with get_engine().begin() as conn:
        n = conn.execute(text("""
            DELETE FROM observation
            WHERE station_id = :station
              AND id NOT IN (
                  SELECT id FROM observation
                  WHERE station_id = :station
                  ORDER BY id DESC LIMIT :keep
              )
        """), {"station": station, "keep": keep}).rowcount
    return int(n or 0)


def load_forecast(station: str = config.STATION_ID):
    """从快照表读回最近一次预报，供离线重跑出图。

    列名与顺序必须与 clean.clean_daily() 的产出完全一致：
    上层 analyze/advice 直接消费这个 DataFrame，列名对不上就是 KeyError。
    这也是为什么本函数放在 db 层而不是 main 层——列契约与 DDL 同源。

    返回空 DataFrame 也带列名，调用方靠 columns 判断有没有数据。
    """
    import pandas as pd

    cols = ["city", "forecast_date", "high_temp", "low_temp",
            "day_text", "night_text", "day_wind", "night_wind"]
    with get_engine().connect() as conn:
        rows = conn.execute(text("""
            SELECT city, forecast_date, high_temp, low_temp,
                   day_text, night_text, day_wind, night_wind
            FROM forecast_daily
            WHERE station_id = :station
            ORDER BY forecast_date
        """), {"station": station}).mappings().all()
    if not rows:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame([dict(r) for r in rows], columns=cols)


def last_fetched_at(station: str = config.STATION_ID) -> str | None:
    """快照表里最近一次真实采集的秒级时间。

    离线重跑时用它标注"数据继承自哪次采集"。
    不能取 result.json 的 generated_at——重跑会刷新它，
    连续 --offline 会让继承链写成"继承自上一次重跑"，与真实采集脱钩。
    """
    with get_engine().connect() as conn:
        row = conn.execute(text("""
            SELECT MAX(fetched_at) FROM forecast_daily WHERE station_id = :station
        """), {"station": station}).fetchone()
    return row[0] if row else None

"""
[INPUT]: 依赖 config.DSN；依赖 sqlalchemy 的 create_engine/text
[OUTPUT]: 导出 get_engine()、init_schema()、upsert_forecast()、insert_forecast_history()、
          insert_observation()、prune_observation()
[POS]: topic1_weather 的存储层。表结构由本文件的 DDL 定义，pipeline 只调用函数不写 SQL；
       forecast_daily 存最新快照（覆盖写），forecast_history 存每次采集的追加历史（不覆盖）
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import json

from sqlalchemy import create_engine, text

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
DDL_FORECAST_HISTORY = """
CREATE TABLE IF NOT EXISTS forecast_history (
    station_id    TEXT NOT NULL,
    city          TEXT,
    forecast_date TEXT NOT NULL,            -- 被预报的那一天
    fetched_date  TEXT NOT NULL,            -- 哪天做出的这次预报（YYYY-MM-DD）
    lead_days     INTEGER,                  -- 提前几天报的 = forecast_date - fetched_date
    high_temp     INTEGER,
    low_temp      INTEGER,
    day_text      TEXT,
    night_text    TEXT,
    day_wind      TEXT,
    night_wind    TEXT,
    fetched_at    TEXT NOT NULL,            -- 精确到秒的采集时间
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
    """按 (station_id, forecast_date) 幂等写入，返回写入行数。"""
    if not rows:
        return 0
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
    with get_engine().begin() as conn:
        conn.execute(sql, rows)
    return len(rows)


def insert_forecast_history(rows: list[dict]) -> int:
    """把本次采集的 7 天预报追加进历史表，返回写入行数。

    与 upsert_forecast 的区别是**不覆盖**：主键含 fetched_date，
    同一天内多次采集会各留一行。为支持"一天采集两次"（07:00 与 19:00），
    fetched_date 只精确到日，同一天内后一次采集会覆盖前一次——
    这是刻意的：日粒度漂移分析不需要区分同一天内的两次采集，
    而精确到秒会让"同一天内的抖动"污染"隔天改口"的信号。
    原始秒级时间仍在 fetched_at 里保留。
    """
    if not rows:
        return 0
    sql = text("""
        INSERT INTO forecast_history
            (station_id, city, forecast_date, fetched_date, lead_days,
             high_temp, low_temp, day_text, night_text, day_wind, night_wind, fetched_at)
        VALUES
            (:station_id, :city, :forecast_date, :fetched_date, :lead_days,
             :high_temp, :low_temp, :day_text, :night_text, :day_wind, :night_wind, :fetched_at)
        ON CONFLICT(station_id, forecast_date, fetched_date) DO UPDATE SET
            city=excluded.city, lead_days=excluded.lead_days,
            high_temp=excluded.high_temp, low_temp=excluded.low_temp,
            day_text=excluded.day_text, night_text=excluded.night_text,
            day_wind=excluded.day_wind, night_wind=excluded.night_wind,
            fetched_at=excluded.fetched_at
    """)
    with get_engine().begin() as conn:
        conn.execute(sql, rows)
    return len(rows)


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

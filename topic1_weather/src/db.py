"""
[INPUT]: 依赖 config.DSN；依赖 sqlalchemy 的 create_engine/text
[OUTPUT]: 导出 get_engine()、init_schema()、upsert_forecast()、insert_observation()
[POS]: topic1_weather 的存储层。表结构由本文件的 DDL 定义，pipeline 只调用函数不写 SQL；重复采集靠唯一键幂等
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


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(config.DSN, future=True)
    return _engine


def init_schema() -> None:
    with get_engine().begin() as conn:
        conn.execute(text(DDL_FORECAST))
        conn.execute(text(DDL_OBS))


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


def insert_observation(row: dict) -> None:
    sql = text("""
        INSERT INTO observation
            (station_id, obs_time, temperature, humidity, pressure,
             wind_text, alarm_json, fetched_at)
        VALUES
            (:station_id, :obs_time, :temperature, :humidity, :pressure,
             :wind_text, :alarm_json, :fetched_at)
    """)
    row = dict(row)
    row["alarm_json"] = json.dumps(row.get("alarm_json") or [], ensure_ascii=False)
    with get_engine().begin() as conn:
        conn.execute(sql, row)

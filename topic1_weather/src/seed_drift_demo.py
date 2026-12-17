"""
[INPUT]: 依赖 db.insert_forecast_history 与 config 的站点号；依赖 data/weather.db 里已有的真实采集行
[OUTPUT]: 写 forecast_history 的 source='demo' 行；导出 seed(days, force)、purge()
[POS]: topic1_weather 的演示数据种子脚本。**只用于补足漂移分析所需的采集日**，不是采集器。
       它回答一个交付问题：课程设计只有两三天，跨天漂移图默认永远出不来。
       本脚本把最近一次真实预报向前回填若干采集日，让漂移图可演示。
       注入的每一行都带 source='demo'，与真实采集的 'live' 严格区分，可随时 purge。
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import argparse
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import db
import logger as logger_mod

log = logger_mod.setup("weather.seed")

# 回填时对温度施加的扰动上限（℃）。真实预报的改口幅度通常在 1-3℃，
# 取 2 能造出可辨认的漂移，又不至于让曲线看起来像随机噪声。
MAX_TEMP_SHIFT = 2

# 天气现象的可替换集合。只在原值附近"改口"，不凭空把晴天改成暴雪——
# 演示数据必须看起来像真实的预报演进，否则漂移图失去说服力。
_TEXT_VARIANTS = {
    "晴": ["晴", "多云"],
    "多云": ["多云", "晴", "阴"],
    "阴": ["阴", "多云"],
    "小雪": ["小雪", "中雪", "阴"],
    "中雪": ["中雪", "小雪"],
    "大雪": ["大雪", "中雪"],
    "小雨": ["小雨", "多云"],
    "中雨": ["中雨", "小雨"],
    "雨夹雪": ["雨夹雪", "小雪"],
}


def _latest_slot(station: str) -> str | None:
    """最近一次真实采集的时次。回填以它为基准。"""
    from sqlalchemy import text
    with db.get_engine().connect() as conn:
        row = conn.execute(text("""
            SELECT fetched_date FROM forecast_history
            WHERE station_id = :station AND COALESCE(source, 'live') = 'live'
            ORDER BY fetched_date DESC LIMIT 1
        """), {"station": station}).fetchone()
    return row[0] if row else None


def _real_rows(slot: str, station: str) -> list[dict]:
    """取出某个采集时次的全部真实预报行，作为回填的基准。"""
    from sqlalchemy import text
    with db.get_engine().connect() as conn:
        rows = conn.execute(text("""
            SELECT * FROM forecast_history
            WHERE station_id = :station AND fetched_date = :slot
            ORDER BY forecast_date
        """), {"station": station, "slot": slot}).mappings().all()
    return [dict(r) for r in rows]


def _mutate(row: dict, rng: random.Random) -> dict:
    """把一行真实预报改造成"更早一次采集"的版本。

    只改温度与天气现象，日期、站点、风保持原样——漂移分析关心的是
    "同一目标日被预报成什么"，风与站点不影响结论。
    """
    out = dict(row)
    for key in ("high_temp", "low_temp"):
        v = out.get(key)
        if v is None:
            continue
        out[key] = int(v) + rng.randint(-MAX_TEMP_SHIFT, MAX_TEMP_SHIFT)
    for key in ("day_text", "night_text"):
        v = out.get(key)
        if v in _TEXT_VARIANTS:
            out[key] = rng.choice(_TEXT_VARIANTS[v])
    return out


def seed(days: int = 2, station: str = config.STATION_ID,
         seed_value: int = 20261217) -> dict:
    """以最近一次真实采集为基准，向前回填 days 个采集日的演示数据。

    回填的时次是每天的 07:00，与真实采集（通常在别的时刻）错开，
    保证主键不冲突，也便于在图上分辨。

    固定随机种子：同一次 seed 跑出来的演示数据必须可复现，
    否则报告里的数字与图对不上。
    """
    db.init_schema()
    latest = _latest_slot(station)
    if not latest:
        log.warning("forecast_history 里没有真实采集行，先跑一次 main.py")
        return {"written": 0, "reason": "没有真实采集行可作基准", "slots": []}

    base_day = datetime.strptime(latest[:10], "%Y-%m-%d")
    base_rows = _real_rows(latest, station)
    if not base_rows:
        return {"written": 0, "reason": "基准时次没有数据行", "slots": []}

    rng = random.Random(seed_value)
    written, slots = 0, []
    for i in range(1, days + 1):
        day = base_day - timedelta(days=i)
        slot = f"{day.strftime('%Y-%m-%d')} 07:00"
        rows = []
        for r in base_rows:
            m = _mutate(r, rng)
            m["fetched_date"] = slot
            m["fetched_at"] = f"{slot}:00"
            m["source"] = "demo"
            m["lead_days"] = (datetime.strptime(m["forecast_date"], "%Y-%m-%d")
                              - day).days
            rows.append(m)
        n = db.insert_forecast_history(rows)
        written += n
        slots.append(slot)
        log.info("回填演示时次 %s：%d 行", slot, n)

    log.warning("已注入 %d 行**演示数据**（source='demo'），时次：%s",
                written, ", ".join(slots))
    log.warning("演示数据不是真实采集，报告与答辩中必须声明。清除：python seed_drift_demo.py --purge")
    return {"written": written, "slots": slots, "reason": ""}


def purge(station: str = config.STATION_ID) -> int:
    """删除全部演示数据，只留真实采集。"""
    from sqlalchemy import text
    with db.get_engine().begin() as conn:
        n = conn.execute(text(
            "DELETE FROM forecast_history "
            "WHERE station_id = :station AND source = 'demo'"),
            {"station": station}).rowcount
    log.info("已清除演示数据 %s 行", n)
    return int(n or 0)


def main() -> None:
    ap = argparse.ArgumentParser(description="课题一漂移演示数据种子")
    ap.add_argument("--days", type=int, default=2, help="向前回填的采集日数（默认 2）")
    ap.add_argument("--station", default=config.STATION_ID)
    ap.add_argument("--purge", action="store_true", help="删除全部演示数据")
    ap.add_argument("--seed", type=int, default=20261217, help="随机种子，固定可复现")
    args = ap.parse_args()

    if args.purge:
        purge(args.station)
        return
    res = seed(args.days, args.station, args.seed)
    if res["written"] == 0:
        log.error("未注入任何数据：%s", res["reason"])


if __name__ == "__main__":
    main()

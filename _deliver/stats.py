"""
[INPUT]: 依赖标准库 sqlite3/json/pathlib，只读三个课题的 DB 与 result.json
[OUTPUT]: 导出 collect() → dict，含三个课题的权威数字（条数/省份/图表数/结论句所需的口径值）
[POS]: _deliver 的交付数字单一事实源。报告、PPT、个人记录三份材料里
       每个出现的数字都必须取自这里——「gen_report 写 123 条，库里 762 条」
       那种自爆矛盾（2026-12-18 实查：报告/PPT/记录三处写死的三份口径
       分别停在 12-16、12-17、12-17 三个不同时点）不允许再发生。
       每次重新生成材料前先跑一遍本模块，打印 diff，人确认后再生成。
[PROTOCOL]: 更新本头后同步检查 ../CLAUDE.md
"""

import json
import sqlite3
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent


def _q(db: Path, sql: str) -> list:
    con = sqlite3.connect(db)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _charts(topic: str) -> int:
    out = _ROOT / topic / "output"
    return len(list(out.glob("*.html"))) if out.exists() else 0


def _topic2() -> dict:
    db = _ROOT / "topic2_market" / "data" / "market.db"
    rows = _q(db, "SELECT COUNT(*) FROM market_quote")[0][0]
    provs = _q(db, "SELECT COUNT(DISTINCT prov_short) FROM market_quote "
                   "WHERE prov_short<>''")[0][0]
    breeds = _q(db, "SELECT COUNT(DISTINCT product) FROM market_quote "
                    "WHERE product<>category")[0][0]
    # 品类均价：地域价差结论句用
    by_cat = dict(_q(db, "SELECT category, ROUND(AVG(price_kg),2) FROM market_quote "
                         "WHERE price_kg IS NOT NULL GROUP BY 1"))
    rng = _q(db, "SELECT category, ROUND(MIN(price_kg),2), ROUND(MAX(price_kg),2) "
                 "FROM market_quote WHERE price_kg IS NOT NULL GROUP BY 1")
    return {
        "rows": rows,
        "provinces": provs,
        "breeds": breeds,
        "by_category": by_cat,                       # {"苹果":6.28,"土豆":1.15}
        "range": {c: (lo, hi) for c, lo, hi in rng},
        "charts": _charts("topic2_market"),
    }


def _topic3() -> dict:
    db = _ROOT / "topic3_jd" / "data" / "jd.db"
    rows = _q(db, "SELECT COUNT(*) FROM jd_item")[0][0]
    cond = dict(_q(db, "SELECT condition, COUNT(*) FROM jd_item GROUP BY 1"))
    brands = _q(db, "SELECT COUNT(DISTINCT brand) FROM jd_item "
                    "WHERE brand IS NOT NULL AND brand<>''")[0][0]
    avg = dict(_q(db, "SELECT condition, ROUND(AVG(price),0) FROM jd_item "
                      "WHERE price IS NOT NULL GROUP BY 1"))
    return {
        "rows": rows,
        "condition": cond,                           # {"全新":278,"二手":1}
        "brands": brands,
        "avg_by_condition": avg,
        "charts": _charts("topic3_jd"),
    }


def _topic1() -> dict:
    db = _ROOT / "topic1_weather" / "data" / "weather.db"
    fc = _q(db, "SELECT COUNT(*) FROM forecast_daily")[0][0]
    obs = _q(db, "SELECT COUNT(*) FROM observation")[0][0]
    # 预警：课题一的报告置顶官方预警，这里取最近一次实况带的预警条数
    alarm = _q(db, "SELECT COUNT(*) FROM observation "
                   "WHERE alarm_json IS NOT NULL AND alarm_json<>'[]'")
    return {
        "forecast_days": fc,
        "observations": obs,
        "alarms": alarm[0][0] if alarm else 0,
        "charts": _charts("topic1_weather"),
    }


def collect() -> dict:
    """返回 {课题一/二/三: 权威数字}。数字与库不一致时以这里为准。"""
    return {"课题一": _topic1(), "课题二": _topic2(), "课题三": _topic3()}


if __name__ == "__main__":
    import pprint
    pprint.pprint(collect())

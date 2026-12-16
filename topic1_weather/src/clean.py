"""
[INPUT]: 依赖 config 的温度阈值；依赖 pandas 做插值与去重
[OUTPUT]: 导出 clean_daily(daily) 返回 (清洗后 DataFrame, 清洗报告 dict)
[POS]: topic1_weather 的清洗层。位于 fetcher 与 db 之间，把接口原始 dict 变成可直接入库的规整表
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import pandas as pd

import config


def clean_daily(daily: list[dict], city: str) -> tuple[pd.DataFrame, dict]:
    """把接口 daily 数组规整成表，并记录每一步剔除了什么。

    接口的坑（实测）：
      1. high/low 是字符串化的整数，个别日期为 None；
      2. 字段命名按"白天/夜间"成对出现，dayText 可能为空而 nightText 有值；
      3. 日期不保证连续（接口只给 7 天，但重抓时可能重叠）。
    """
    report = {"raw": len(daily), "dropped_invalid_date": 0,
              "dropped_out_of_range": 0, "filled_missing_temp": 0}

    df = pd.DataFrame(daily)
    if df.empty:
        return df, report

    df = df.rename(columns={"high": "high_temp", "low": "low_temp",
                            "dayText": "day_text", "nightText": "night_text"})
    df["city"] = city

    # 1) 日期必须可解析，否则整行无意义
    df["forecast_date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    bad = df["forecast_date"].isna()
    report["dropped_invalid_date"] = int(bad.sum())
    df = df[~bad].copy()

    # 2) 温度转数值
    for col in ("high_temp", "low_temp"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    # 3) 物理上不可能的取值直接置空（不是删除整行，避免丢掉当天天气现象）
    for col in ("high_temp", "low_temp"):
        mask = df[col].notna() & (
            (df[col] < config.TEMP_MIN) | (df[col] > config.TEMP_MAX))
        report["dropped_out_of_range"] += int(mask.sum())
        df.loc[mask, col] = None

    # 4) 缺失温度按时间顺序线性插值（7 天序列，前后都有值时可插）
    before = int(df[["high_temp", "low_temp"]].isna().sum().sum())
    df = df.sort_values("forecast_date").reset_index(drop=True)
    df[["high_temp", "low_temp"]] = (
        df[["high_temp", "low_temp"]]
        .interpolate(method="linear", limit_direction="both")
        .round(0)
    )
    after = int(df[["high_temp", "low_temp"]].isna().sum().sum())
    report["filled_missing_temp"] = before - after

    # 5) 拼风信息，空值统一成 None 而不是字符串 "nan"
    df["day_wind"] = (df["dayWindDirection"].fillna("") + df["dayWindScale"].fillna(""))
    df["night_wind"] = (df["nightWindDirection"].fillna("") + df["nightWindScale"].fillna(""))
    for col in ("day_text", "night_text", "day_wind", "night_wind"):
        df[col] = df[col].replace("", None)

    keep = ["city", "forecast_date", "high_temp", "low_temp",
            "day_text", "night_text", "day_wind", "night_wind"]
    report["clean"] = len(df)
    return df[keep], report

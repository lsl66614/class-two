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
        # 空表也要交出同构的 report：main 无条件读 report["clean"]，
        # 接口回空 daily 数组时少了这个键会在写日志时抛 KeyError
        report["clean"] = 0
        return df, report

    df = df.rename(columns={"high": "high_temp", "low": "low_temp",
                            "dayText": "day_text", "nightText": "night_text"})
    df["city"] = city

    # 风字段接口「成对出现」但不保证齐全（dayText 可能为空而 nightText 有值）。
    # 改版少回一个字段时 .get() 兜底成空串——直接下标访问会 KeyError 崩掉整轮采集，
    # 一条缺失字段不该让 07:00 的定时任务死掉（对抗性测试 2026-12-19 实测）
    for col in ("dayWindDirection", "dayWindScale", "nightWindDirection", "nightWindScale"):
        if col not in df.columns:
            # object dtype 是关键：str dtype 上 .loc[mask] = None 产出 NaN 而不是 None，
            # 规则层判 is None 会漏掉它（pandas 3.x 实测）
            df[col] = pd.Series([""] * len(df), dtype=object)
            report["missing_field"] = report.get("missing_field", 0) + len(df)

    # 1) 日期必须可解析，否则整行无意义
    df["forecast_date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    bad = df["forecast_date"].isna()
    report["dropped_invalid_date"] = int(bad.sum())
    df = df[~bad].copy()

    # 报警签名：日期步剔光全部行而前面没剔过任何行 = 平台改了日期格式
    # （「2026年12月18日」这类写法 pd.to_datetime 吃不下）。与课题二同构的三层报警。
    if df.empty and report["dropped_invalid_date"] == report["raw"] and report["raw"] > 0:
        report["all_dates_bad"] = True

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

    # 5) 拼风信息，空值统一成 None 而不是字符串 "nan" 或 NaN
    #    空串 → None 必须用 mask 赋值 + object dtype：
    #    pandas 3.x 的 str dtype 上 Series.replace("", None) 与 .loc[mask]=None
    #    都产出 NaN 而不是 None，下标判 `is None` 的规则层会漏掉它（实测）
    df["day_wind"] = (df["dayWindDirection"].fillna("") + df["dayWindScale"].fillna(""))
    df["night_wind"] = (df["nightWindDirection"].fillna("") + df["nightWindScale"].fillna(""))
    for col in ("day_text", "night_text", "day_wind", "night_wind"):
        df[col] = df[col].astype(object)
        df.loc[df[col] == "", col] = None

    keep = ["city", "forecast_date", "high_temp", "low_temp",
            "day_text", "night_text", "day_wind", "night_wind"]
    report["clean"] = len(df)
    return df[keep], report

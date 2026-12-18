"""
[INPUT]: 依赖 config 的价格阈值与换算系数；依赖 pandas
[OUTPUT]: 导出 clean(rows) 返回 (清洗后 DataFrame, 清洗报告)、split_place(place)、
          parse_price(text)、keep_columns()
[POS]: topic2_market 的清洗层。把"元/斤"统一成"元/公斤"，从 place 拆出省/市/县三级，剔除非报价行。
       保留 breed_filter（筛选条件）与 product（列表项品种名）两列，两者不是同一个东西。
       任何一步把行剔光都正常返回空表，不抛异常。
       唯独日期步剔光全部行时置 all_dates_bad=True（报警签名：平台改了日期格式），
       由 main 打 error 日志、report.md 渲染告警块——不报警的话这轮会静默产出空库
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import re

import pandas as pd

import config

# 省份名按长度降序，保证 "黑龙江" 先于任何更短前缀被匹配
_PROV_NAMES = sorted(config.PROVINCES.keys(), key=len, reverse=True)
_PROV_NAMES = [p for p in _PROV_NAMES if p != "全国"]
# 省名后可能跟"省/市/自治区"等后缀，需要剥掉再拆市
_PROV_SUFFIX = re.compile(r"^(省|市|自治区|壮族自治区|回族自治区|维吾尔自治区)")
_CITY_RE = re.compile(r"^(?P<city>.+?(?:市(?!场)|自治州|地区|盟))")
_COUNTY_RE = re.compile(r"^(?P<county>.+?(?:区(?!域)|县|市(?!场)|旗))")


def split_place(place: str | None) -> dict:
    """把产地拆成 省/市/县。

    不用正则猜省份：惠农网的产地串没有统一分隔，"云南昭通市" 这类
    「省名+市名」连写会让贪婪正则把整串当成省名。改为拿已知省份表做前缀匹配。
    """
    if not place:
        return {"prov": None, "city": None, "county": None, "detail": None}

    prov = next((p for p in _PROV_NAMES if place.startswith(p)), None)
    if prov is None:
        return {"prov": None, "city": None, "county": None, "detail": place}

    rest = place[len(prov):]
    rest = _PROV_SUFFIX.sub("", rest)

    city = county = None
    m = _CITY_RE.match(rest)
    if m:
        city = m.group("city")
        rest = rest[len(city):]
        m2 = _COUNTY_RE.match(rest)
        if m2:
            county = m2.group("county")
            rest = rest[len(county):]

    return {"prov": prov, "city": city, "county": county,
            "detail": rest or None}


def parse_price(text: str | None) -> tuple[float | None, str | None]:
    """'1.02元/斤' → (1.02, '斤')；'5元/箱' → (5.0, '箱')；无"数字+元/单位"结构 → (None, None)

    单位不做白名单过滤，原样返回。为什么：若正则只认 斤/公斤/千克/kg/吨，
    那么"5元/箱"会因为没有数字被算成「无价格」，报告里的「单位未知」永远为 0——
    两类本该分开统计的剔除原因被合并成一类，看报告的人就分不清
    "页面没写价" 与 "写了价但单位看不懂"。归一与剔除交给调用方。

    负号必须捕获：'(-1.5元/斤)' 若跳过负号会解析成正数 1.5，落在价格阈值内
    不被剔除——一条负值行情以正数身份进库（对抗性测试 2026-12-19 实测）。
    """
    if not text:
        return None, None
    m = re.search(r"(-?[\d.]+)\s*元\s*/\s*([^\s\d，,。；;、()（）]+)", text)
    if not m:
        return None, None
    try:
        return float(m.group(1)), m.group(2)
    except ValueError:
        return None, None


def clean(rows: list[dict]) -> tuple[pd.DataFrame, dict]:
    report = {"raw": len(rows), "drop_no_price": 0, "drop_unknown_unit": 0,
              "drop_out_of_range": 0, "converted": 0}

    df = pd.DataFrame(rows)
    if df.empty:
        # 空表也要交出同构的 report：main 直接读 report["clean"]，
        # 少了这个键，「一条都没采到」的轮次会在写日志时抛 KeyError。
        report["drop_bad_date"] = 0
        report["clean"] = 0
        return df, report

    # 1) 价格解析
    parsed = df["price_raw"].map(parse_price)
    df["price_val"] = [p[0] for p in parsed]
    df["price_unit"] = [p[1] for p in parsed]
    report["drop_no_price"] = int(df["price_val"].isna().sum())
    df = df[df["price_val"].notna()].copy()

    # 2) 单位归一：斤 ×2，公斤/千克/kg ×1，吨 ×1000（吨价在行情页少见但要兜住）
    def to_kg(row):
        v, u = row["price_val"], row["price_unit"]
        if u == "斤":
            report["converted"] += 1
            return v * config.JIN_TO_KG
        if u in ("公斤", "千克", "kg"):
            return v
        if u == "吨":
            return v / 1000.0
        return None

    df["price_kg"] = df.apply(to_kg, axis=1)
    bad_unit = df["price_kg"].isna()
    report["drop_unknown_unit"] = int(bad_unit.sum())
    df = df[~bad_unit].copy()

    # 3) 物理异常值（负值也归越界：行情页偶发负号录入，×2 后 0.1~500 的
    #    区间过滤挡不住它——「-1.5元/斤」解析成 1.5 就漏过去了）
    mask = (df["price_kg"] < config.PRICE_MIN) | (df["price_kg"] > config.PRICE_MAX)
    report["drop_out_of_range"] = int(mask.sum())
    df = df[~mask].copy()

    # 4) 日期与产地
    df["trade_date"] = pd.to_datetime(df["trade_date"], errors="coerce")
    bad_date = df["trade_date"].isna()
    report["drop_bad_date"] = int(bad_date.sum())
    df = df[~bad_date].copy()

    # 前面每一步都可能把全部行剔光。空表继续往下走会在 .str 访问器上报
    # "Can only use .str accessor with string values"，那不是业务错误，
    # 而是"这份数据一条都用不上"——必须正常返回空表，让上层照常出报告。
    # 不能直接 df[keep_columns()]：此时 prov_short/city/county 还没建出来，
    # 取列会 KeyError。必须从零构造同构空表。
    if df.empty:
        report["clean"] = 0
        # 签名：前面三步（价格/单位/越界）剔了 0 条，唯独日期步剔光——
        # 平台改了日期格式才会这样（如「2026年12月18日」）。若不报警，
        # 这轮采集会静默产出空库，报告显示"有效 0 条"而无人知道为什么。
        # 其他剔除原因非零时是正常的数据质量剔除，不报警。
        if report["drop_bad_date"] == report["raw"] and report["raw"] > 0:
            report["all_dates_bad"] = True
        return pd.DataFrame(columns=keep_columns()), report

    places = df["place"].map(split_place)
    df["prov"] = [p["prov"] for p in places]
    df["city"] = [p["city"] for p in places]
    df["county"] = [p["county"] for p in places]
    # 省名去掉"省/市/自治区"后缀，便于与 config.PROVINCES 对齐
    df["prov_short"] = df["prov"].str.replace(r"(省|市|自治区|壮族自治区|回族自治区|维吾尔自治区)$",
                                              "", regex=True)

    df["price_kg"] = df["price_kg"].round(2)
    df["trade_date"] = df["trade_date"].dt.strftime("%Y-%m-%d")

    report["clean"] = len(df)
    return df[keep_columns()].reset_index(drop=True), report


def keep_columns() -> list[str]:
    """清洗后保留的列。抽成函数是为了空表分支也能返回同构的列，
    否则上层 `df["price_kg"]` 之类的访问在空表上会抛 KeyError。

    breed_filter 记录"这条报价是从哪个品种筛选下抓到的"。它不是 product——
    product 是列表项自己写的品种名（全国口径下什么品种都有），
    breed_filter 是我们主动选的那个筛选条件。两者在"红富士/全国"组合里恰好一致，
    在"全国/全国"组合里则完全不同。分开记才能回答"哪些数据来自定向抓取"。
    """
    return ["category", "trade_date", "product", "place", "prov_short",
            "city", "county", "price_kg", "price_raw", "price_unit",
            "page", "breed_filter", "province_filter"]

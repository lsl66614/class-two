"""
[INPUT]: 依赖 config 的价格阈值与换算系数；依赖 pandas
[OUTPUT]: 导出 clean(df) 返回 (清洗后 DataFrame, 清洗报告)
[POS]: topic2_market 的清洗层。把"元/斤"统一成"元/公斤"，从 place 拆出省/市/县三级，剔除非报价行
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
    """'1.02元/斤' → (1.02, '斤')；'2.5元/公斤' → (2.5, '公斤')；无数字 → (None, None)"""
    if not text:
        return None, None
    m = re.search(r"([\d.]+)\s*元\s*/\s*(斤|公斤|千克|kg|吨)", text)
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

    # 3) 物理异常值
    mask = (df["price_kg"] < config.PRICE_MIN) | (df["price_kg"] > config.PRICE_MAX)
    report["drop_out_of_range"] = int(mask.sum())
    df = df[~mask].copy()

    # 4) 日期与产地
    df["trade_date"] = pd.to_datetime(df["trade_date"], errors="coerce")
    bad_date = df["trade_date"].isna()
    report["drop_bad_date"] = int(bad_date.sum())
    df = df[~bad_date].copy()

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
    keep = ["category", "trade_date", "product", "place", "prov_short",
            "city", "county", "price_kg", "price_raw", "price_unit",
            "page", "province_filter"]
    return df[keep].reset_index(drop=True), report

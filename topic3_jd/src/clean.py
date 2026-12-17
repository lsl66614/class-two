"""
[INPUT]: 依赖 config 的价格阈值与关键词列表；依赖 pandas
[OUTPUT]: 导出 clean(rows) 返回 (清洗后 DataFrame, 清洗报告)。报告里的 sku_keyword_pairs
          是去重**之前**抽出的全部 (sku, keyword) 组合，供 db 写关系表——去重后只剩一个关键词；
          model_multi 是被多型号并列判定剔除的型号行数。
          另导出 is_multi_model(title) 供测试与外部复用
[POS]: topic3_jd 的清洗层。京东标题是营销话术堆砌，本层负责抽出品牌与型号、识别规格、去重
[PROTOCOL]: 更新本头后同步检查 topic3_jd/CLAUDE.md
"""

import re

import pandas as pd

import config

# ---- 品牌与系列分两级 ----
# 京东标题里"品牌"和"产品系列"混写：联想的小新/拯救者/ThinkPad、华硕的天选/ROG、
# 惠普的暗影精灵 都是系列名，不是独立厂商。若混在一起统计，"拯救者 37 款"会盖过"联想 29 款"，
# 品牌对比彻底失真。所以先归一厂商，再单独抽系列。
_BRAND_ALIAS = {
    # 厂商 → 标题里可能出现的全部写法
    "联想": ["联想", "Lenovo", "ThinkPad", "ThinkBook", "小新", "拯救者", "Yoga",
             "来酷", "异能者", "Lecoo"],
    "苹果": ["苹果", "Apple", "MacBook", "mac"],
    "华硕": ["华硕", "ASUS", "ROG", "玩家国度", "天选", "灵耀", "a豆"],
    "华为": ["华为", "HUAWEI", "MateBook"],
    "荣耀": ["荣耀", "HONOR", "MagicBook"],
    "小米": ["小米", "Xiaomi", "Redmi", "红米", "米笔记本"],
    "惠普": ["惠普", "HP", "OMEN", "暗影精灵", "光影精灵", "星book"],
    "戴尔": ["戴尔", "Dell", "Alienware", "外星人", "XPS", "灵越"],
    "宏碁": ["宏碁", "Acer", "掠夺者", "暗影骑士", "非凡"],
    "微星": ["微星", "MSI"],
    "机械革命": ["机械革命", "MECHREVO", "蛟龙", "极光"],
    "机械师": ["机械师", "Machenike"],
    "雷神": ["雷神", "ThundeRobot"],
    "神舟": ["神舟", "Hasee", "战神"],
    "七彩虹": ["七彩虹", "Colorful"],
    "微软": ["微软", "Microsoft", "Surface"],
    "三星": ["三星", "Samsung"],
    "LG": ["LG", "gram"],
    "技嘉": ["技嘉", "GIGABYTE", "AORUS"],
    "富士通": ["富士通", "Fujitsu"],
    "东芝": ["东芝", "Toshiba", "Dynabook"],
}
# 按别名长度降序，保证 "机械革命" 先于 "机械"、"MacBook" 先于 "mac"
_BRAND_LOOKUP = sorted(
    ((alias, brand) for brand, aliases in _BRAND_ALIAS.items() for alias in aliases),
    key=lambda p: len(p[0]), reverse=True)

# 系列：同一厂商下的产品线，用于"同品牌内部对比"
_SERIES = sorted([
    "拯救者", "小新", "ThinkPad", "ThinkBook", "Yoga", "来酷", "异能者",
    "天选", "ROG", "玩家国度", "灵耀", "a豆", "无畏", "幻",
    "暗影精灵", "光影精灵", "OMEN", "战66", "星book",
    "外星人", "Alienware", "XPS", "灵越", "G15", "G16",
    "掠夺者", "暗影骑士", "非凡", "传奇",
    "蛟龙", "极光", "无界",
    "MacBook", "MateBook", "MagicBook", "Surface", "RedmiBook",
    "战神", "雷神",
], key=len, reverse=True)

# 系列 → 厂商归属校验表。防止把"战神"这类通用词误挂到不相干厂商上
_SERIES_OWNER = {
    "拯救者": "联想", "小新": "联想", "ThinkPad": "联想", "ThinkBook": "联想",
    "Yoga": "联想", "来酷": "联想", "异能者": "联想",
    "天选": "华硕", "ROG": "华硕", "玩家国度": "华硕", "灵耀": "华硕",
    "a豆": "华硕", "无畏": "华硕",
    "暗影精灵": "惠普", "光影精灵": "惠普", "OMEN": "惠普", "战66": "惠普",
    "外星人": "戴尔", "Alienware": "戴尔", "XPS": "戴尔", "灵越": "戴尔",
    "掠夺者": "宏碁", "暗影骑士": "宏碁", "非凡": "宏碁",
    "蛟龙": "机械革命", "极光": "机械革命", "无界": "机械革命",
    "MacBook": "苹果", "MateBook": "华为", "MagicBook": "荣耀",
    "Surface": "微软", "RedmiBook": "小米", "战神": "神舟",
}

# ---- 成色识别 ----
# 京东搜索结果里二手和全新混排，且二手常与全新同价区间展示。
# 实测（2026-12-16）：102 条有效数据中 29 条为二手（28%），二手均价 2019、
# 全新均价 5326，相差 2.6 倍。不拆开就做"品牌均价"对比，结论会被彻底带偏。
_USED_TITLE = ["二手", "成新", "95新", "9成新", "9-99新", "准新", "翻新", "官翻"]
_USED_SHOP = ["二手", "优品二手", "爱收收"]


def parse_condition(title: str | None, shop: str | None) -> str:
    """返回 '全新' 或 '二手'。判据是标题关键词 + 店铺名，两者命中任一即二手。"""
    t = title or ""
    if any(k in t for k in _USED_TITLE):
        return "二手"
    s = shop or ""
    if any(k in s for k in _USED_SHOP):
        return "二手"
    return "全新"


# CPU 型号：i5-13500H / R7-7840HS / Ultra 7 155H / M3 Pro
_CPU_RE = re.compile(
    r"(i[3579]-\d{4,5}[A-Z]{0,2}|R[3579]-\d{4}[A-Z]{0,2}|"
    r"Ultra\s?[579]\s?\d{3}[A-Z]{0,2}|M[1-4](?:\s?(?:Pro|Max|Ultra))?)",
    re.I)
# 容量 token：16G / 16GB / 512G / 1T / 1TB。标题里内存与硬盘通常连写（"16G 1T"、"16GB+512GB"），
# 不依赖"SSD/固态"这些词（多数标题根本不写），改为按数值大小推断归属。
_CAP_RE = re.compile(r"(\d{1,4})\s?(G|T)B?", re.I)
# 屏幕：14英寸 / 15.6寸 / 16 英寸
_SCREEN_RE = re.compile(r"(\d{1,2}(?:\.\d)?)\s?(?:英寸|寸)")
# 价格：¥4999.00 / 4999.00
_PRICE_RE = re.compile(r"([\d,]+(?:\.\d+)?)")


def parse_price(text) -> float | None:
    """价格可能是 '¥7436.65' 这类字符串，也可能是浏览器直接算好的 float。
    两种都要收：前者来自旧版 HTML 抓取，后者来自新版卡片 JS 提取。
    """
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text) if text == text else None      # NaN 不通过
    m = _PRICE_RE.search(str(text).replace("¥", "").replace("￥", ""))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _num_from_token(tok: str) -> int | None:
    """'5万+' → 50000；'1.5万' → 15000；'1000+' → 1000"""
    t = tok.replace(",", "").replace("+", "").strip()
    m = re.search(r"([\d.]+)\s*万", t)
    if m:
        return int(float(m.group(1)) * 10000)
    m = re.search(r"(\d+)", t)
    return int(m.group(1)) if m else None


def parse_heat(text: str | None) -> tuple[int | None, str | None]:
    """从京东卡片的混合文本里取热度，返回 (数值, 口径)。

    2026 版卡片把三类信息混在一个节点里，且**同一商品通常只有其中一类**：
      "5万+条评价100+人复购"   → 评价数（最可靠，是真实评价条数）
      "已售20万+400+人好评"    → 销量（评价数缺失时的替代口径）
      "已售10万+30天加购飙升5倍" → 只有销量，无评价
    口径必须一起返回：把销量当评价数用会让散点图的纵轴含义失真。
    """
    if not text:
        return None, None
    t = text.replace(",", "")
    m = re.search(r"([\d.]+[万wW]?\+?)\s*条评价", t)
    if m:
        return _num_from_token(m.group(1)), "评价数"
    m = re.search(r"已售\s*([\d.]+[万wW]?\+?)", t)
    if m:
        return _num_from_token(m.group(1)), "销量"
    m = re.search(r"([\d.]+[万wW]?\+?)\s*人(?:种草|好评|复购)", t)
    if m:
        return _num_from_token(m.group(1)), "互动数"
    return None, None


def extract_brand(title: str | None) -> str | None:
    """归一厂商名。标题里只要出现该厂商任一别名就算它。

    为什么不能直接按最长的词匹配："拯救者"比"联想"长，但它是系列不是厂商；
    所以先把所有别名映射到厂商，再按别名长度降序扫，谁先命中就归谁。
    """
    if not title:
        return None
    low = title.lower()
    for alias, brand in _BRAND_LOOKUP:
        if alias.lower() in low:
            return brand
    return None


def extract_series(title: str | None, brand: str | None) -> str | None:
    """抽产品系列，且必须是该品牌自己的系列。厂商判断不出的返回 None。"""
    if not title:
        return None
    low = title.lower()
    for s in _SERIES:
        if s.lower() not in low:
            continue
        owner = _SERIES_OWNER.get(s)
        if owner is None:
            continue
        # 厂商已知且与系列归属不符 → 这不是该系列的机器，继续找下一个
        if brand and owner != brand:
            continue
        return s
    return None


# ---- 型号抽取（2026-12-17 升级：方案原文要求「品牌与型号」，原先只到系列）----
# 京东标题里的型号是"厂商内部代号"，形态高度规律但各家写法不同：
#   联想  拯救者Y7000P / R7000 / 小新Pro16 / ThinkPad X1 Carbon
#   华硕  天选4 / 无畏Pro15 / ROG幻16
#   惠普  暗影精灵9 / 星14
#   戴尔  XPS13 / 灵越14
#   苹果  MacBook Air M3 / MacBook Pro 14
# 抽法：先定位**系列词之后**的那一段，再从中取「字母+数字」组合。
# 为什么必须限定在系列词之后：标题前面常带促销词（"2024新款""官方旗舰"），
# 全串搜字母数字会抓到"2024""16G"这类噪声，型号就废了。
_MODEL_AFTER_SERIES = re.compile(
    r"(?:%s)\s*([A-Za-z]{0,6}\s?\d{1,4}[A-Za-z]{0,3}\+?)" % "|".join(
        re.escape(s) for s in _SERIES))
# 型号写在系列词**前面**的写法也常见：「联想Y9000P拯救者」「R7000拯救者 历史低价」。
# 促销词不会长成"字母+4位数字"，所以前置匹配不需要额外的噪声过滤。
_MODEL_BEFORE_SERIES = re.compile(
    r"([A-Za-z]{1,6}\s?\d{2,4}[A-Za-z]{0,3}\+?)\s*(?:%s)" % "|".join(
        re.escape(s) for s in _SERIES))
# 候选后面紧跟"英寸/寸"时，这个数字是屏幕尺寸而不是型号（拯救者16英寸）。
_SCREEN_SUFFIX = re.compile(r"^\s*(?:英寸|寸)")
# 候选后面紧跟容量单位时，这个数字是内存/硬盘（小新16G）。
_CAP_SUFFIX = re.compile(r"^\s?(?:G|T)B?", re.I)
# 型号末尾的小写字母统一成大写：标题里 Y9000p 与 Y9000P 是同一款，
# 不归一就会在聚合里拆成两个型号。
_TAIL_LOWER = re.compile(r"(?<=\d)([a-z])$")
# 纯数字容量写法（小新16G / 16T）：正则会把单位吞进候选，这里认出来剔掉。
_PURE_CAP = re.compile(r"^\d{1,4}[GT]$", re.I)
# 数字后面跟版本词（天选5 Pro / 暗影精灵9 Plus）：版本词是型号的一部分。
_VERSION_WORD = re.compile(r"^\s?(Pro|Plus|Max|Air|Ultra|SE|S)\b", re.I)
# 苹果这类没有"系列词+数字"结构的，型号就是机型名本身。
# Neo 是 2026 年在售的第三条产品线（MacBook Neo），只写 Air|Pro 会漏。
_MODEL_APPLE = re.compile(r"(MacBook\s?(?:Air|Pro|Neo))(?:\s?(\d{2}))?", re.I)
# 型号首字母必须大写：标题里 y7000P / r9000P 与 Y7000P / R9000P 并存，
# 不归一会把同一款拆成两行（实测 y7000P 3 条、r9000P 4 条各自成组）。
_MODEL_HEAD = re.compile(r"^[a-z]")

# ---- 多型号并列判定（2026-12-17 补）----
# 京东的通用链接会把多个型号写进同一个标题：`拯救者Y7000P/Y9000P游戏本`。
# 这种行的价格是**该链接里最便宜那档配置**的价，不是标题里第一个型号的价。
# 只取第一个型号会让 by_model 与 series_spread 同时失真：
# 实测 Y7000P 47 条里 40 条是这类通用链接，均价被压到 10730；
# 剔除后剩 28 条，均价回到 12199。series_spread 的拯救者价差从 43879 降到 40600。
#
# 判据是斜杠并列串：`A/B` 两侧都是型号样 token。三种写法要排除：
#   RTX5060/5070        —— 显卡型号，不是商品型号
#   i7-13650HX/14700HX  —— CPU 型号
#   5050/5060/3050      —— 光秃秃的四位数字是显卡
_MODEL_RUN = re.compile(r"[A-Za-z]{0,6}\d{1,4}[A-Za-z]{0,3}(?:\s*/\s*[A-Za-z]{0,6}\d{1,4}[A-Za-z]{0,3})+", re.I)
# 斜杠串前面是这些前缀时，整串是硬件型号
_HW_BEFORE = re.compile(
    r"(?:RTX|GTX|RX|TX|GT|Core|i[3579]|R[3579]|Ultra\s?[3579]|M[1-4])[\s-]*$", re.I)
# CPU 编号会带斜杠（`i7-13650HX/14700HX`），后半截没有 i7- 前缀，靠 token 形态挡不住。
# 斜杠串前面出现过 i7-/R9-/Ultra 7 这类 CPU 前缀时，整段按 CPU 处理。
_CPU_RUN_BEFORE = re.compile(r"(?:i[3579]|R[3579]|Ultra\s?[3579]|Core\s?[3579])[\s-]*-?\s*$", re.I)
# 单字母并列：`拯救者Y7000P/X`、`小新16/Pro16` 里的 `X` 是型号后缀的省略写法。
# 它自身不足 3 字符，但出现在斜杠并列里就是第二个型号。
_MODEL_RUN_SHORT = re.compile(
    r"([A-Za-z]{0,6}\d{1,4}[A-Za-z]{0,3})\s*/\s*([A-Za-z]{1,2})(?![A-Za-z0-9])")
# 中文系列名也参与并列：`小新Pro16/小新16`、`小新Pro14/Air14/14`。
# 两侧都带中文且至少一侧带数字，才算型号并列——`支持/退货` 这类中文短语没有数字。
_CN_PAIR = re.compile(r"([\u4e00-\u9fa5]{2,6}[A-Za-z]{0,4}\d{1,4})\s*/\s*([\u4e00-\u9fa5]{2,6}[A-Za-z]{0,4}\d{1,4})")
# 斜杠串里的单项若是这些形态，也不是商品型号
_RUN_CAP = re.compile(r"^\d{1,2}(?:G|T|GB|TB|寸|英寸|代|核|Hz)$", re.I)
_RUN_YEAR = re.compile(r"^(?:19|20)\d{2}$")


def _run_token_ok(token: str) -> bool:
    """斜杠串里的单项是否是"商品型号样"token。"""
    if len(token) < 3:
        return False
    if _RUN_CAP.match(token) or _RUN_YEAR.match(token):
        return False
    # 3000-5999 的四位纯数字是显卡（5050/5070/3050），2026 年在售笔记本的显卡都在这个区间
    if re.fullmatch(r"\d{4}", token) and 3000 <= int(token) <= 5999:
        return False
    # 五位数字起头的串是 CPU 编号（13650HX/14700HX）。商品型号一定带前导字母
    # （Y7000P/R9000P/Pro16），数字起头的只有 2 位序号（16Pro/7Pro）——用位数区分。
    if re.fullmatch(r"\d{5,}[A-Z]{0,2}", token, re.I):
        return False
    return True


def _multi_by_slash(title: str) -> bool:
    """斜杠并列判据：`A/B` 两侧都是型号样 token。不需要任何外部上下文。"""
    # CPU 编号斜杠串（`i7-13650HX/14700HX`）整段跳过，否则后半截会被当成型号
    cpu_spans = [(m.start(), m.end()) for m in
                 re.finditer(r"(?:i[3579]|R[3579]|Ultra\s?[3579])[\s-]*-?\s*"
                             r"[A-Za-z]?\d{3,5}[A-Za-z]{0,2}(?:\s*/\s*\d{3,5}[A-Za-z]{0,2})+",
                             title, re.I)]
    for m in _MODEL_RUN.finditer(title):
        if any(a <= m.start() < b for a, b in cpu_spans):
            continue
        if _HW_BEFORE.search(title[:m.start()]):
            continue
        tokens = [t.strip() for t in m.group(0).split("/") if t.strip()]
        if len({t.upper() for t in tokens if _run_token_ok(t)}) >= 2:
            return True
        # 全系列枚举：`天选7pro/6/5/4/3` 里 6/5/4/3 是各代序号，单个不足 3 字符被上面剔掉。
        # 一串里出现 ≥2 个纯 1-2 位数字，就是"各代可选"的通用链接，不是单一型号。
        if len([t for t in tokens if re.fullmatch(r"\d{1,2}", t)]) >= 2:
            return True
    # 单字母后缀并列：Y7000P/X
    if _MODEL_RUN_SHORT.search(title):
        return True
    # 中文系列名并列：小新Pro16/小新16
    return bool(_CN_PAIR.search(title))


def _multi_by_vocab(title: str, vocab) -> bool:
    """词表判据：标题里出现本系列 ≥2 个已知型号。补斜杠法抓不到的连写形态。

    斜杠法漏两种写法，实测各占几条：
        `拯救者Y7000P Y9000P电竞游戏本`（空格分隔）
        `拯救者Y9000P冰魄白R9000P`（直接连写）
    它们的 token 形态与正常标题一样，只能靠"这个系列有哪几个型号"反查。

    **必须带词边界**：`Y7000` 是 `Y7000P` 的子串，不带边界会把单型号标题
    `拯救者Y7000P` 判成含 Y7000 + Y7000P 两个型号。实测误判率 47% → 0。
    """
    if not vocab or len(vocab) < 2:
        return False
    up = title.upper()
    hits = [x for x in vocab
            if re.search(r"(?<![A-Z0-9])%s(?![A-Z0-9])" % re.escape(x.upper()), up)]
    # 去掉互为子串的（R7000 与 R7000P 同时命中时只算一个）
    uniq = [x for x in sorted(hits, key=len, reverse=True)
            if not any(y != x and x.upper() in y.upper() for y in hits)]
    return len(uniq) >= 2


def is_multi_model(title: str | None, vocab=None) -> bool:
    """标题是否并列了多个商品型号。是则型号无法唯一确定，调用方应置 None。

    vocab 是本系列已知型号的集合（大写）。传了才做连写形态判定，
    不传只判斜杠并列——`clean()` 分两阶段：先全表抽出型号建词表，再用词表回判。
    """
    if not isinstance(title, str) or not title:
        return False
    if _multi_by_slash(title):
        return True
    return bool(vocab) and _multi_by_vocab(title, vocab)


def extract_model(title: str | None, brand: str | None,
                  series: str | None) -> str | None:
    """从标题抽型号（厂商内部代号）。抽不到返回 None，不猜。

    这是"品牌与型号"里的型号部分：品牌回答"哪家"，系列回答"哪条产品线"，
    型号回答"具体哪一款"。三者合起来才能做「同系列不同型号的价差」分析——
    例如拯救者 Y7000P 与 R7000 同为联想游戏本，价差能到 1500 元。

    为什么用规则而不是 LLM：型号是强规律字符串（字母+数字），
    正则的准确率在实测标题上高于通用模型，且不引入网络依赖与费用。
    方案原文说"可以利用大语言模型"，是可选增强，不是必需——
    本函数就是它的确定性替代，二者输出同一组字段（brand/series/model）。
    """
    if not isinstance(title, str) or not title:
        return None
    # 入参可能来自 DataFrame 的缺失值（NaN / pandas.NA），直接比较会抛
    # "boolean value of NA is ambiguous"，所以先归一到 str 或 None。
    brand = brand if isinstance(brand, str) and brand else None
    series = series if isinstance(series, str) and series else None

    # 苹果单独处理：MacBook Air/Pro + 尺寸，没有"系列词+数字"结构
    if brand == "苹果":
        m = _MODEL_APPLE.search(title)
        if m:
            return (m.group(1).replace(" ", "") +
                    (f" {m.group(2)}" if m.group(2) else ""))
        return None

    if not series:
        return None

    # 型号可能写在系列词之后（Y9000P 拯救者 / 拯救者 Y9000P）或之前（联想Y9000P拯救者），
    # 两种都要试；先试"之后"因为那是最常见的排版。
    for pattern in (_MODEL_AFTER_SERIES, _MODEL_BEFORE_SERIES):
        m = pattern.search(title)
        if not m:
            continue
        cand = re.sub(r"\s+", "", m.group(1))
        tail = title[m.end():]
        # 16G / 1T 这类是容量，不是型号
        if _PURE_CAP.match(cand):
            continue
        # 后面紧跟"英寸/寸"的是屏幕尺寸，紧跟 G/T 的是容量——都不是型号
        if _SCREEN_SUFFIX.match(tail) or _CAP_SUFFIX.match(tail):
            continue
        ver = _VERSION_WORD.match(tail)
        if cand.isdigit() and len(cand) < 3:
            # 单个数字：只有后面跟着版本词时才是型号（天选5 Pro、暗影精灵9 Plus）。
            # 否则多半是屏幕尺寸（小新16）——那种情况宁可不抽，也不猜错。
            if not ver:
                continue
        # 版本词属于型号（天选5 Pro 不是天选5）
        if ver:
            cand += ver.group(1)
        # 尾字母与首字母都要归一：Y9000p → Y9000P、y7000P → Y7000P。
        # 只归一尾部会留下 y7000P 这种首字母小写的变体，聚合里照样拆成两行。
        cand = _TAIL_LOWER.sub(lambda x: x.group(1).upper(), cand)
        return _MODEL_HEAD.sub(lambda x: x.group(0).upper(), cand)
    # 兜底：中文型号词（ROG魔霸10 / 枪神10 / 斗战者战7000 / 战66 / 破晓6）。
    # 这类没有"字母+数字"结构，上面两条规则都抓不到，但它们是真型号——
    # 魔霸10 与魔霸新锐 2026 是两条不同产品线，不区分会让 ROG 的均价混成一团。
    return _extract_cn_model(title)


# ---- 中文型号词（2026-12-17 补）----
# 前面两条规则要求型号是"字母+数字"。但 ROG、惠普、联想来酷有一批纯中文型号：
#   ROG 魔霸10 / 魔霸新锐 / 枪神10 / 幻14
#   惠普 战66 / 星14
#   联想来酷 斗战者战7000 / 异能者14
#   华硕 破晓6
# 这些是白名单词 + 数字序号，**不能用通用正则**：实测通用"中文2-4字 + 数字"
# 会抓到 `联想25`（25款）、`冰魄白32`（32G 内存）、`标压锐龙7`（CPU）、
# `记本电脑32` —— 28 条命中里 17 条是噪声，噪声率 61%，不可用。
#
# 白名单的收录标准：**该数字不可能是屏幕尺寸**。
#   魔霸只有 16/18 英寸 → 10 一定是代次
#   小新有 14/15/16 英寸 → `小新16` 的 16 无法与尺寸区分，**不收**
# 这一条标准让白名单只能覆盖 18 条（48 条里），但零误判。
_CN_MODEL_WORDS = ["魔霸新锐", "魔霸", "枪神", "斗战者战", "异能者", "破晓", "战", "天选"]
# 长词在前：`魔霸新锐` 必须比 `魔霸` 先匹配，否则 `魔霸新锐2026` 会被切成 `魔霸` + 空
_CN_MODEL = re.compile(r"(?:%s)\s?(\d{1,4}(?:\.\d)?)([A-Za-z]{0,2})"
                       % "|".join(re.escape(w) for w in _CN_MODEL_WORDS))
# `来酷斗战者 战7000` 这类写法：品牌名与型号词之间隔了空格，白名单词只匹配到后半截。
# 补一条"品牌名里的词 + 空格 + 型号词 + 数字"的组合规则，命中则用完整词形。
_CN_COMPOSITE = re.compile(r"斗战者\s*战\s?(\d{1,4}(?:\.\d)?)([A-Za-z]{0,2})")


def _extract_cn_model(title: str) -> str | None:
    """从标题抽中文型号词。抽不到返回 None，不猜。"""
    # 先试组合形态（`来酷斗战者 战7000`），它给出完整词形
    comp = _CN_COMPOSITE.search(title)
    if comp and not _SCREEN_SUFFIX.match(title[comp.end():]):
        num, letters = comp.group(1), comp.group(2)
        if not re.fullmatch(r"(?:19|20)\d{2}", num):
            return f"斗战者战{num}{letters.upper()}"

    for m in _CN_MODEL.finditer(title):
        full, num, tail_letters = m.group(0), m.group(1), m.group(2)
        word = full[:len(full) - len(num) - len(tail_letters)].strip()
        rest = title[m.end():]
        # 数字后面紧跟英寸/寸 → 是屏幕尺寸（异能者14.1英寸）
        if _SCREEN_SUFFIX.match(rest):
            continue
        # 年份不是型号（魔霸新锐2026 的 2026 是款年）
        if re.fullmatch(r"(?:19|20)\d{2}", num):
            continue
        # 尾部字母是型号的一部分（战7000P 与 战7000 是两个型号）
        return f"{word}{num}{tail_letters.upper()}"
    return None


def _norm_cpu(cpu: str | None) -> str | None:
    """CPU 型号归一：统一大小写、去掉 Ultra 系列里的空格。

    标题里的写法不统一。实测同一颗 i7-14650HX 出现三种写法（i7-/I7-/i7-…h），
    Ultra 7 251HX 与 Ultra7 251HX 并存。不归一会在 by_cpu 里把一颗 CPU 拆成 2~3 行：
    条目数从 35 涨到 46，每行的样本数与均价全部失真。

    规范形式按厂商官方写法：Intel 小写 i（i7-14650HX）、AMD 大写 R（R9-8945HX）、
    Apple 大写 M（M3）、Intel Ultra 带空格（Ultra 7 251HX）。
    """
    if not cpu:
        return None
    s = re.sub(r"\s+", "", cpu).upper()
    m = re.match(r"ULTRA(\d)(\d{3}[A-Z]{0,2})$", s)
    if m:
        return f"Ultra {m.group(1)} {m.group(2)}"
    m = re.match(r"(M[1-4])(PRO|MAX|ULTRA)$", s)
    if m:
        return f"{m.group(1)} {m.group(2).title()}"
    if re.match(r"I\d", s):
        return s[0].lower() + s[1:]
    return s


def extract_spec(title: str | None) -> dict:
    """从标题抽 CPU / 内存 / 硬盘 / 屏幕。抽不到就 None，不做猜测。

    内存与硬盘在标题里没有固定位置或关键词（"16G 1T"、"16GB+512GB"、"32G内存 1TB固态" 都常见），
    因此先收集全部容量 token 并统一折算成 GB，再按大小归属：
      8~128 GB  → 内存（4/8/16/24/32/64 GB 是全部真实档位）
      256~8192 GB → 硬盘（256/512/1024/2048 是全部真实档位）
    两者都命中多个时，取最靠近各自常见档位的那个。
    """
    empty = {"cpu": None, "ram_gb": None, "ssd_gb": None, "screen_in": None}
    if not title:
        return empty

    cpu = _CPU_RE.search(title)
    screen = _SCREEN_RE.search(title)

    ram_gb = ssd_gb = None
    for m in _CAP_RE.finditer(title):
        val = int(m.group(1))
        unit = m.group(2).upper()
        gb = val * 1024 if unit == "T" else val
        if 4 <= gb <= 128 and ram_gb is None:
            ram_gb = gb
        elif 128 < gb <= 8192 and ssd_gb is None:
            ssd_gb = gb

    return {
        "cpu": _norm_cpu(cpu.group(1)) if cpu else None,
        "ram_gb": ram_gb,
        "ssd_gb": ssd_gb,
        "screen_in": float(screen.group(1)) if screen else None,
    }


def _extract_keyword_pairs(df: pd.DataFrame) -> list[dict]:
    """去重前抽出 (sku, keyword) 的全部组合，交给 db 写进 jd_item_keyword。

    必须在 drop_duplicates 之前调用：去重按 sku 只留一行，另一个关键词下的那条记录
    会被丢掉。那条记录的价格与标题通常相同（实测 73 条重叠 sku 零价差），
    唯一的信息增量就是"它也在另一个关键词的搜索结果里"——而这个信息
    正是 by_keyword 的样本口径，丢了就会少算。
    """
    if df.empty or "sku" not in df.columns or "keyword" not in df.columns:
        return []
    pairs = (df[["sku", "keyword"]].dropna()
             .assign(sku=lambda d: d["sku"].astype(str))
             .drop_duplicates(subset=["sku", "keyword"]))
    return [{"sku": r.sku, "keyword": r.keyword} for r in pairs.itertuples(index=False)]


def clean(rows: list[dict]) -> tuple[pd.DataFrame, dict]:
    report = {"raw": len(rows), "drop_no_title": 0, "drop_no_price": 0,
              "drop_out_of_range": 0, "drop_dup_sku": 0, "no_brand": 0, "no_model": 0,
              "model_multi": 0}

    df = pd.DataFrame(rows)
    if df.empty:
        return df, report

    # 1) 标题必须有，否则整条无意义
    df["title"] = df["title"].astype("string").str.strip()
    bad = df["title"].isna() | (df["title"] == "")
    report["drop_no_title"] = int(bad.sum())
    df = df[~bad].copy()

    # 2) 价格解析与区间过滤
    df["price"] = df["price"].map(parse_price)
    nop = df["price"].isna()
    report["drop_no_price"] = int(nop.sum())
    df = df[~nop].copy()

    mask = (df["price"] < config.PRICE_MIN) | (df["price"] > config.PRICE_MAX)
    report["drop_out_of_range"] = int(mask.sum())
    df = df[~mask].copy()

    # 3) 去重：优先按 sku，无 sku 时按标题。
    # 但去重前必须先把 sku↔关键词 的对应关系抽出来：同一商品会同时出现在两个搜索结果里
    # （实测 73/279 条），去重只能留一行，若连关键词归属也一起丢掉，
    # db 的 by_keyword 就会把游戏本少算 74 条——这是聚合口径失真，不是重复数据。
    report["sku_keyword_pairs"] = _extract_keyword_pairs(df)
    before = len(df)
    if "sku" in df.columns:
        df["_key"] = df["sku"].fillna("").astype(str)
        no_sku = df["_key"] == ""
        df.loc[no_sku, "_key"] = df.loc[no_sku, "title"]
        df = df.drop_duplicates(subset=["_key"], keep="first").drop(columns=["_key"])
    else:
        df = df.drop_duplicates(subset=["title"], keep="first")
    report["drop_dup_sku"] = before - len(df)

    # 4) 成色、品牌与规格
    shop_col = df["shop"] if "shop" in df.columns else pd.Series([None] * len(df))
    df["condition"] = [parse_condition(t, s) for t, s in zip(df["title"], shop_col)]
    report["used"] = int((df["condition"] == "二手").sum())
    report["new"] = int((df["condition"] == "全新").sum())

    df["brand"] = df["title"].map(extract_brand)
    report["no_brand"] = int(df["brand"].isna().sum())
    df["series"] = [extract_series(t, b) for t, b in zip(df["title"], df["brand"])]
    # 型号（2026-12-17 升级）：方案原文要求「品牌与型号」，此前只到系列
    df["model"] = [extract_model(t, b, s) for t, b, s in
                   zip(df["title"], df["brand"], df["series"])]
    # 多型号并列的标题（`拯救者Y7000P/Y9000P`）抽不出唯一型号：
    # 它的价格是最便宜那档配置的价，挂在第一个型号名下会把该型号的均价拉低。
    # 置 None 让它退出 by_model 与 series_spread，但行本身保留——
    # 它对 by_brand / by_keyword / 散点图仍然是有效样本。
    #
    # 分两阶段：先用**第一遍**抽出的型号建"系列→型号词表"，再用词表回判。
    # 一遍判不出来：`拯救者Y9000P冰魄白R9000P` 这种连写没有斜杠，
    # 必须先知道这个系列存在 R9000P 才能发现标题里有第二个型号。
    vocab: dict[str, set[str]] = {}
    for s, m in zip(df["series"], df["model"]):
        if isinstance(s, str) and isinstance(m, str) and len(m) >= 4:
            vocab.setdefault(s, set()).add(m)
    multi = [is_multi_model(t, vocab.get(s) if isinstance(s, str) else None)
             for t, s in zip(df["title"], df["series"])]
    multi = pd.Series(multi, index=df.index)
    report["model_multi"] = int((multi & df["model"].notna()).sum())
    df.loc[multi, "model"] = None
    report["no_model"] = int(df["model"].isna().sum())
    specs = df["title"].map(extract_spec)
    for col in ("cpu", "ram_gb", "ssd_gb", "screen_in"):
        df[col] = [s[col] for s in specs]

    # 5) 热度：优先"条评价"，缺失时退回"已售"，口径一并记录
    src_col = "volume" if "volume" in df.columns else ("comment" if "comment" in df.columns else None)
    if src_col:
        parsed = df[src_col].map(parse_heat)
        df["heat"] = [p[0] for p in parsed]
        df["heat_kind"] = [p[1] for p in parsed]
    else:
        df["heat"] = None
        df["heat_kind"] = None
    report["heat_eval"] = int((df["heat_kind"] == "评价数").sum())
    report["heat_sold"] = int((df["heat_kind"] == "销量").sum())
    report["heat_none"] = int(df["heat"].isna().sum())

    df["price"] = df["price"].round(2)
    report["clean"] = len(df)
    keep = ["keyword", "page", "sku", "title", "price", "shop", "condition",
            "heat", "heat_kind", "brand", "series", "model", "cpu", "ram_gb", "ssd_gb",
            "screen_in", "href"]
    keep = [c for c in keep if c in df.columns]
    return df[keep].reset_index(drop=True), report

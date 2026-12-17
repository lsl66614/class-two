"""
[INPUT]: 依赖 pathlib 定位项目根
[OUTPUT]: 导出路径常量、品类映射 CATEGORIES、品种映射 BREEDS、省份映射 PROVINCES、
          DSN、请求头、限速参数、登录墙判定阈值
[POS]: topic2_market/src 的配置中枢。品种/省份/品类 ID 全部来自实测（2026-12-17 从
       /hangqing/cdlist-2001636-0-0-0-0-1/ 的筛选控件 <a href> 逐条解析），改动前必须重抓页面核对
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA_DIR = BASE / "data"
OUTPUT_DIR = BASE / "output"
DATA_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# ---- 数据源 ----
# 惠农网行情列表页。URL 结构（2026-12-17 实测确认）：
#   cdlist-<品类ID>-<品种ID>-<省ID>-0-0-<页>/
#   品种 ID 在**第 2 段**（紧跟品类），不是第 3 段。
#   例：cdlist-2001636-1035-0-0-0-1/ = 苹果/红富士/全国
#       cdlist-2001636-1035-0-15-0-1/ = 苹果/红富士/山东
#   品种ID=0 表示不限品种；省ID=0 表示全国不限
BASE_URL = "https://www.cnhnb.com/hangqing/cdlist-{cat}-{breed}-{prov}-0-0-{page}/"

# 实测得到的品类 ID（2026-12-16 从 /hangqing/ 首页与品类页交叉确认）
CATEGORIES = {
    "苹果": 2001636,     # 注意：这是"全部品类"的 ID，苹果品类页 /hangqing/pingguo/ 走的也是它
    "砂糖橘": 101034,
}

# 实测得到的品种 ID（2026-12-17 从 .spec-breed-area 第二个筛选行解析，共 31 个）
# 每个品种组合都有自己独立的「前 5 页免费额度」与独立的声明总数，
# 因此遍历多个品种能拿到远超单一口径的样本，且完全不碰登录墙。
BREEDS = {
    "苹果": {
        "爱妃苹果": 64624, "国光": 1065, "嘎啦": 1036, "寒富": 1069,
        "红富士": 1035, "红将军": 1264, "红露苹果": 13458, "花牛": 1047,
        "华硕苹果": 1080, "红星苹果": 1042, "红元帅": 14285, "黄元帅": 1052,
        "金红123": 13911, "金世纪苹果": 17049, "锦绣红": 52357, "龙丰果": 13994,
        "辽伏苹果": 1039, "鲁丽苹果": 103891, "龙帅苹果": 163269, "美八": 1064,
        "奶油富士": 20972, "秦脆": 101034, "秦冠": 1068, "青苹果": 14404,
        "瑞雪": 111626, "瑞香红": 127323, "瑞阳": 159939, "藤木苹果": 1043,
        "王林": 1041, "维纳斯黄金苹果": 92876, "中秋王苹果": 16583,
    },
}

# 实测得到的省份 ID（页面筛选控件原文）
PROVINCES = {
    "全国": 0, "河北": 3, "山西": 4, "内蒙古": 5, "辽宁": 6, "吉林": 7,
    "黑龙江": 8, "江苏": 10, "浙江": 11, "安徽": 12, "福建": 13, "江西": 14,
    "山东": 15, "河南": 16, "湖北": 17, "湖南": 18, "广东": 19, "广西": 20,
    "海南": 21, "四川": 23, "贵州": 24, "云南": 25, "西藏": 26, "陕西": 27,
    "甘肃": 28, "青海": 29, "宁夏": 30, "新疆": 31,
    "北京": 45081, "天津": 45082, "上海": 45083, "重庆": 45084,
}

# ---- 存储 ----
# DSN = "mysql+pymysql://user:pwd@127.0.0.1:3306/crawler?charset=utf8mb4"
DSN = f"sqlite:///{(DATA_DIR / 'market.db').as_posix()}"

# ---- 抓取纪律 ----
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": "https://www.cnhnb.com/hangqing/",
}
TIMEOUT = 20
RETRY_TIMES = 3

# 页间隔。2026-12-17 实测（.probe/probe_window.py、probe_quota.py）：
#   503 是**滑动窗口内的请求配额**，不是瞬时速率限制：
#     · 冷却 600s 后，10s 间隔连打 9 个全 200，第 10 个 503（窗口约 100s）
#     · 12s 间隔时第 7 个 503；150s 冷却后首请求仍 503
#     · 冷启动第一个请求查任意品种都 200 —— 503 与品种无关，是出口 IP 的计数
#   间隔只能放缓消耗，真正决定成败的是「一次窗口内打几个」+「冷却多久」。
PAGE_INTERVAL_SEC = 10.0

# 命中 503 后的冷却秒数。实测 150s 不够，600s 可完全恢复，取 600s。
# 关键：命中后必须**整轮停下**，不是单请求重试。旧实现 sleep(45) 后
# raise_for_status 触发 tenacity 再重试 3 次，每次又撞 503，把封禁拖得更长。
RATE_LIMIT_BACKOFF = 600

# 单次运行内的请求预算。配额约 9~10 个/窗口，留一个余量给探测失败，
# 超过就停下等冷却，不要一头撞上去。
REQUEST_BUDGET = 9

# 未登录可见页数上限。实测第 6 页起 li.market-list-item 数量为 0，且登录弹窗从
# display:none 变为可见。这是**登录墙**，不是平台没有更多数据——每个「品种 × 省份」
# 组合各自有独立的 5 页额度，扩大样本靠展开组合，不是靠翻第 6 页。
MAX_PAGES = 5

# 登录墙判定：页面含 .m-dialog 且该节点 style 里**没有** display:none，
# 同时列表项为 0 条。两个条件同时成立才判定为墙，避免把正常页误判
# （正常页也带同一个 m-dialog 节点，只是隐藏着）。
LOGIN_WALL_TEXT = "继续浏览，请登录"

# ---- 清洗阈值（元/公斤，换算后）----
PRICE_MIN, PRICE_MAX = 0.1, 500.0
JIN_TO_KG = 2.0              # 1 公斤 = 2 斤

# ---- 聚合统计的样本下限 ----
# 样本量从 4 组合扩到「品种 × 省份」后重新评估（2026-12-17 实测）：
#   省份 3 条下限会让广西/浙江/湖南/广东（各 3 条）挤进均价榜前列——
#   3 条样本的均值不是"这个省的价格"，是噪声。提到 5 条：仍保留 14 个省，
#   但把 3~4 条的噪声省挡掉。
#   品种同理：31 个品种里 6 个声明总数为 0，大量品种只有 1~4 条，
#   提到 5 条挡住"一条报价霸榜"。
PROV_MIN_N = 5
PRODUCT_MIN_N = 5

# ---- 调度（scheduler.py 用）----
# 默认每天跑一次。行情本身是日粒度（trade_date 只到天），
# 抓得再勤也拿不到新行情，只会白耗配额、加速触发 503。
# 而且一次完整采集要分多轮、跨几十分钟冷却，不适合放进更密的间隔。
SCHEDULE_MODE = "cron"              # "cron" | "interval"
SCHEDULE_CRON_HOURS = (10,)         # 每天 10:00
SCHEDULE_CRON_MINUTE = 0
SCHEDULE_INTERVAL_HOURS = 24        # SCHEDULE_MODE="interval" 时生效

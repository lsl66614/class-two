"""
[INPUT]: 依赖 pathlib 定位项目根
[OUTPUT]: 导出路径常量、省份映射 PROVINCES、品类映射 CATEGORIES、DSN、请求头与限速参数
[POS]: topic2_market/src 的配置中枢。省份/品类 ID 全部来自实测（2026-12-16），改动前必须重新抓页面核对
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA_DIR = BASE / "data"
OUTPUT_DIR = BASE / "output"
DATA_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# ---- 数据源 ----
# 惠农网行情列表页。URL 结构：cdlist-<品类ID>-0-<省ID>-0-0-<页>
#   省ID=0 表示全国不限；品类ID=2001636 表示全部品类
BASE_URL = "https://www.cnhnb.com/hangqing/cdlist-{cat}-0-{prov}-0-0-{page}/"

# 实测得到的品类 ID（2026-12-16 从 /hangqing/ 首页与品类页交叉确认）
CATEGORIES = {
    "苹果": 2001636,     # 注意：这是"全部品类"的 ID，苹果品类页 /hangqing/pingguo/ 走的也是它
    "砂糖橘": 101034,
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
PAGE_INTERVAL_SEC = 5.0      # 页间隔。实测 2.5 秒连打 20 次会触发 503，5 秒稳定
RATE_LIMIT_BACKOFF = 45      # 命中 503 后的强制冷却秒数（实测 10 秒即可恢复，留余量）
# 平台硬上限：实测第 6 页起返回的页面不含列表项（HTML 里只剩 1 条分页链接、无总条数文案）。
# 无论声明总数多少（苹果全国 378 条、山东 94 条），免费可见都只有 5 页 = 75 条。
# 这不是抓取失败，是惠农网的展示限制，翻更多页拿不到数据。
MAX_PAGES = 5

# ---- 清洗阈值（元/公斤，换算后）----
PRICE_MIN, PRICE_MAX = 0.1, 500.0
JIN_TO_KG = 2.0              # 1 公斤 = 2 斤

"""
[INPUT]: 依赖 pathlib 定位项目根
[OUTPUT]: 导出路径常量、关键词列表、DSN、新版选择器、登录态 profile 路径与限速参数
[POS]: topic3_jd/src 的配置中枢。选择器取自 2026-12-16 实测，京东改版时只需改本文件
[PROTOCOL]: 更新本头后同步检查 topic3_jd/CLAUDE.md
"""

from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA_DIR = BASE / "data"
OUTPUT_DIR = BASE / "output"
DATA_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# ---- 登录态 ----
# playwright-cli 用这个 profile 目录，登录一次后 Cookie 常驻。
# 与用户日常浏览器隔离，避免污染；也避免动任何系统代理配置。
#
# 必须 headed 打开（见 HEADED）。headless 的 UA 带 HeadlessChrome，
# 京东直接按这个特征拦搜索，Cookie 全对也照样返回「访问频繁」。
# .jdprofile 是 2026-12-17 之前 headless 反复请求过的目录，已被标记，故另起 .jdprofile2。
PROFILE_DIR = str(BASE.parent / ".jdprofile2")
HEADED = True

# ---- 目标 ----
# 方案原文：「爬取京东商城指定商品关键词（如"笔记本电脑"）前 2-3 页的商品数据」。
# 2026-12-17 升级：页数从 2 提到 3（方案上限），关键词从一个扩到两个——
# 两个关键词才能回答「同品类内不同子类（轻薄本 vs 游戏本）的价格结构是否不同」，
# 单关键词的比价只是「一台机器 vs 另一台机器」，撑不起"品类市场"的结论。
KEYWORDS = ["笔记本电脑", "游戏本"]
SEARCH_URL = "https://search.jd.com/Search?keyword={kw}&enc=utf-8&page={page}"
MAX_PAGES = 3                     # 每关键词抓前 3 页（60 条/页 × 3，方案要求 2-3 页）

# ---- 选择器（2026-12-16 在 Mira 内置浏览器实测确认）----
# 2026 版搜索页是 React + CSS Modules，类名带哈希（_price_9y3st_31），旧版 li.gl-item 已彻底失效。
# 实测命中数：li.gl-item=0、div.gl-i-wrap=0、[data-sku]=60/页。
# 因此统一用属性锚点 + 类名前缀匹配，不写死哈希值。
SEL_ITEM = "div[data-sku]"              # 商品卡片根节点
SEL_TITLE = "[title]"                   # 卡片内 title 属性最长者即商品名
SEL_PRICE = '[class*="_price_"]'        # 可能带小数（¥7436.65）也可能不带（¥7428）
SEL_SHOP = '[class*="_name_3z0zc"]'     # 店铺名
SEL_VOLUME = '[class*="_goods_volume"]' # 评价/销量/种草混合文本
SCROLL_STEPS = 6                        # 懒加载：一页 60 条，需滚到 60% 才全部渲染

# ---- 存储 ----
DSN = f"sqlite:///{(DATA_DIR / 'jd.db').as_posix()}"

# ---- 抓取纪律 ----
# 京东对高频访问极敏感（未登录直接返回「抱歉由于访问频繁导致无法搜索」）。
# 两种间隔必须分开，不能混用：
#   PAGE_INTERVAL_SEC    同一关键词内翻页的间隔，也用于每次 playwright-cli 调用前的冷却
#   KEYWORD_INTERVAL_SEC 换关键词的间隔，由 main 在关键词循环里执行
# 旧实现把 KEYWORD_INTERVAL_SEC 的 sleep 写在页循环末尾，等于用"换关键词"的等待
# 去等"翻页"，而多个关键词之间反而没有间隔——风控最先打的就是这里。
PAGE_INTERVAL_SEC = 8
KEYWORD_INTERVAL_SEC = 15
NAV_TIMEOUT_MS = 45000
SCROLL_WAIT_MS = 1200

# 单次 playwright-cli 调用的重试次数（仅对超时与临时失败重试，会话失效不重试）
RETRY_TIMES = 3

# ---- 清洗阈值（元）----
PRICE_MIN, PRICE_MAX = 100.0, 50000.0     # 笔记本合理区间

# ---- 调度（scheduler.py 用）----
# 默认每天跑一次：价格日粒度足够，抓太勤只会喂风控。
# 且历史表主键是 (sku, fetched_date)，同一天内多次采集本来也只留最后一次。
SCHEDULE_MODE = "cron"              # "cron" | "interval"
SCHEDULE_CRON_HOURS = (9,)          # 每天 09:00
SCHEDULE_CRON_MINUTE = 0
SCHEDULE_INTERVAL_HOURS = 12        # SCHEDULE_MODE="interval" 时生效

# 错过触发点后仍允许补跑多久（秒）。京东一轮采集是「2 关键词 × 3 页 + 换词冷却 15 秒」，
# 实测约 3-5 分钟（单页滚动 21.7 秒 × 6 页 + 冷却）。取 30 分钟留足余量：
# 风控导致的重试会显著拉长单轮耗时，600 秒（10 分钟）偏紧。
MISFIRE_GRACE_SEC = 1800

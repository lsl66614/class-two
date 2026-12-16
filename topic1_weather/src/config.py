"""
[INPUT]: 依赖 pathlib.Path 定位项目根目录
[OUTPUT]: 导出 BASE/DATA_DIR/OUTPUT_DIR、STATION_ID、DSN、请求头、限速与调度参数、
          历史预报与漂移分析阈值、观测表保留条数
[POS]: topic1_weather/src 的配置中枢，被 fetcher/clean/db/advice/analyze/main/scheduler 共同引用；不含任何业务逻辑
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

from pathlib import Path

BASE = Path(__file__).resolve().parent.parent          # topic1_weather/
DATA_DIR = BASE / "data"
OUTPUT_DIR = BASE / "output"
DATA_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# ---- 数据源 ----
# 中国气象局官网页面本身有 WAF，直连会拿到「WEB 应用防火墙」页；
# 其前端调用的两个 JSON 接口不做校验，是唯一稳定入口。
STATION_ID = "57083"                                    # 57083 = 郑州
API_FORECAST = "https://weather.cma.cn/api/weather/view"   # 7 天预报
API_NOW = "https://weather.cma.cn/api/now/{station}"       # 实时观测 + 预警

# ---- 存储 ----
# 默认 SQLite，开箱即跑；换 MySQL 只改这一行：
#   DSN = "mysql+pymysql://user:pwd@127.0.0.1:3306/crawler?charset=utf8mb4"
DSN = f"sqlite:///{(DATA_DIR / 'weather.db').as_posix()}"

# ---- 抓取纪律 ----
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Referer": f"https://weather.cma.cn/web/weather/{STATION_ID}.html",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
TIMEOUT = 15
RETRY_TIMES = 3
# 二次访问同一页面曾被 WAF 阻断，因此两次请求之间强制冷却
COOLDOWN_SEC = 3

# ---- 数据清洗阈值 ----
TEMP_MIN, TEMP_MAX = -50, 50        # 超出即判为异常记录

# ---- 历史预报与漂移分析 ----
# 漂移分析至少要两个采集日的同一目标日才能比较。只有一次采集时，
# forecast_history 里每个目标日只有一行，无漂移可言——此时跳过出图并在 result.json 标记。
DRIFT_MIN_FETCH_DAYS = 2            # 至少这么多个采集日才做漂移分析
DRIFT_MIN_TEMP_DELTA = 1            # 温度变化 >= 该值才算"改口"（单位 ℃）

# ---- 观测表保留策略 ----
# 实时观测只增不删会缓慢膨胀，且只有"最近怎么样"有价值。
# 按条数保留而不是按天：采集频率改了也不会失控。
OBS_KEEP_ROWS = 2000

# ---- 定时调度（scheduler.py 读取）----
# 天气是低频变化数据，且数据源有 WAF 与冷却限制，不适合高频轮询。
# cron 模式对应真实使用场景：早上出门前查一次、傍晚看次日安排时查一次。
SCHEDULE_MODE = "cron"              # "cron" | "interval"
SCHEDULE_CRON_HOURS = (7, 19)       # 每天 07:00 与 19:00
SCHEDULE_CRON_MINUTE = 0
SCHEDULE_INTERVAL_HOURS = 3         # SCHEDULE_MODE="interval" 时生效

"""
[INPUT]: 依赖 pathlib.Path 定位项目根目录
[OUTPUT]: 导出 BASE/DATA_DIR/OUTPUT_DIR、STATION_ID、DSN、请求头、限速与调度参数、
          历史预报与漂移分析阈值、观测表保留条数、数据陈旧阈值 STALE_HOURS
[POS]: topic1_weather/src 的配置中枢，被 fetcher/clean/db/advice/analyze/main/scheduler 共同引用；不含任何业务逻辑。
       STALE_HOURS 由采集周期推导（见文末），不独立拍定——两者分开写会漂移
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

# 错过触发点后仍允许补跑多久（秒）。天气一轮采集只发 2 个请求、秒级完成，
# 但带 3 秒冷却与最多 3 次退避重试（2/4/8 秒），极端情况约 1 分钟。
# 取 10 分钟：足够覆盖重试，又不会让「昨晚错过的那次」拖到今天下午才补跑。
MISFIRE_GRACE_SEC = 600

# ---- 数据陈旧判定（main._check_stale 读取）----
# 阈值必须由采集周期推导，不能独立拍定。实测踩过的坑：
# cron 是 (7, 19)，两次采集正好间隔 12 小时；原阈值写死 12，判定用 `age > 12`。
# 于是 19:00 准点启动时 age=12.0000 判"新鲜"，晚 1 秒启动 age=12.0003 就判"陈旧"——
# 而 misfire_grace_time=600 本身就允许晚 10 分钟补跑，补跑必然误报。
# 改成「最长周期 × 倍数」：倍数 1.5 表示漏掉一次采集就报警，留半天容错。
STALE_MULTIPLIER = 1.5


def _schedule_period_hours() -> float:
    """当前调度配置下，两次采集之间最长的间隔小时数。

    取最长而非最短：陈旧判定问的是"正常情况下最多能多久不更新"，
    一天跑三次时最短间隔 5 小时，但夜间那段 12 小时才是真正的空档。
    """
    if SCHEDULE_MODE != "cron":
        return float(SCHEDULE_INTERVAL_HOURS)
    hours = sorted(SCHEDULE_CRON_HOURS)
    if len(hours) < 2:
        return 24.0
    gaps = [b - a for a, b in zip(hours, hours[1:])]
    gaps.append(hours[0] + 24 - hours[-1])      # 跨午夜那段
    return float(max(gaps))


# 默认 12 × 1.5 = 18 小时：19:00 准点（age 12.0）与补跑（age 12.2）都判新鲜，
# 漏掉一次采集（age 24.0）才报警。
STALE_HOURS = _schedule_period_hours() * STALE_MULTIPLIER

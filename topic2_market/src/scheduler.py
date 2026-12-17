"""
[INPUT]: 依赖 apscheduler 的 BlockingScheduler/BackgroundScheduler 与 CronTrigger/IntervalTrigger；
         依赖 main.run_once；依赖 logger.setup
[OUTPUT]: 导出 build_scheduler()、run_forever()、run_once_job()，提供每日定时采集
[POS]: topic2_market 的调度层。与 main 单向依赖（main 不知道调度的存在），
       保证 run_once 既能被定时器调，也能被 CLI 手工调一次。
       一轮采集要分多轮、跨几十分钟冷却，因此默认每天只跑一次
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import logging
import sys
from datetime import datetime
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import logger as logger_mod
import main as main_mod

log = logger_mod.setup("market.scheduler")

# APScheduler 自己也会打日志，默认会把 INFO 级别的东西混进我们的日志文件。
# 压到 WARNING：作业执行成败我们自己记，不需要它复述。
logging.getLogger("apscheduler").setLevel(logging.WARNING)


def run_once_job() -> None:
    """定时任务体。异常必须自己吞掉——抛出会让调度器停掉整个作业。

    惠农网的 503 是累计配额封禁，某一轮打不满是常态，下一轮还要继续跑。
    用 exception 而非 warning：带堆栈，排查时才知道挂在哪一层。
    """
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log.info("定时采集开始")
    try:
        res = main_mod.run_once()
        log.info("[%s] 完成，清洗后 %s 条，库里累计 %s 行",
                 stamp, res["clean_report"]["clean"], res["db_total_rows"])
    except Exception as exc:                                   # noqa: BLE001
        log.exception("[%s] 采集失败 %s: %s", stamp, type(exc).__name__, exc)


def build_scheduler(blocking: bool = True):
    """构造调度器。

    blocking=True  → BlockingScheduler，run_forever 用（脚本常驻）
    blocking=False → BackgroundScheduler，测试或嵌到别的程序里用

    触发方式二选一，由 config.SCHEDULE_MODE 决定：
      "cron"     → 每天固定时刻（默认 10:00）
      "interval" → 固定间隔小时数（config.SCHEDULE_INTERVAL_HOURS）
    """
    sched = BlockingScheduler() if blocking else BackgroundScheduler()

    if config.SCHEDULE_MODE == "cron":
        # APScheduler 的 hour 参数只接受字符串或列表，不接受元组——
        # 传元组会被 str() 成 "(10,)"，报 Unrecognized expression "(10"。
        hours = ",".join(str(h) for h in config.SCHEDULE_CRON_HOURS)
        sched.add_job(
            run_once_job, CronTrigger(hour=hours, minute=config.SCHEDULE_CRON_MINUTE),
            id="market_daily", replace_existing=True,
            misfire_grace_time=600,       # 机器休眠错过触发点时，10 分钟内补跑
            coalesce=True,                # 错过多次只补一次，不连发
        )
        desc = (f"每日 {config.SCHEDULE_CRON_HOURS} 时的 "
                f"{config.SCHEDULE_CRON_MINUTE:02d} 分")
    else:
        sched.add_job(
            run_once_job, IntervalTrigger(hours=config.SCHEDULE_INTERVAL_HOURS),
            id="market_interval", replace_existing=True,
            misfire_grace_time=600, coalesce=True,
        )
        desc = f"每 {config.SCHEDULE_INTERVAL_HOURS} 小时"

    log.info("调度器已配置：%s", desc)
    return sched


def _print_jobs(sched) -> None:
    """打印作业与下次触发时间。

    必须在 sched.start() 之后调用：APScheduler 3.11 的 Job.next_run_time 是
    延迟属性，调度器启动前访问会抛 AttributeError（用 hasattr 判断也会抛）。
    因此这里只在启动后调用，并用 try 兜住。
    """
    for j in sched.get_jobs():
        try:
            nxt = j.next_run_time
        except AttributeError:
            nxt = None
        log.info("  作业 %s 触发器 %s 下次触发 %s", j.id, j.trigger, nxt or "(待计算)")


def run_forever() -> None:
    """常驻运行。Ctrl-C 优雅退出，不留僵尸线程。"""
    sched = build_scheduler(blocking=True)
    log.info("（提示：BlockingScheduler.start() 会阻塞，Ctrl-C 退出）")
    try:
        sched.start()          # 阻塞在这里，直到 Ctrl-C
    except (KeyboardInterrupt, SystemExit):
        log.info("收到退出信号，正在停止调度器…")
        sched.shutdown(wait=False)
        log.info("已停止")


if __name__ == "__main__":
    # 支持 `python scheduler.py --once` 立即跑一次（便于验证调度链路，不用等定时点）
    if "--once" in sys.argv:
        run_once_job()
    else:
        run_forever()

"""
[INPUT]: 依赖 apscheduler 的 BlockingScheduler/BackgroundScheduler 与 CronTrigger/IntervalTrigger；
         依赖 config.SCHEDULE_MODE / SCHEDULE_CRON_HOURS / SCHEDULE_CRON_MINUTE /
         SCHEDULE_INTERVAL_HOURS / MISFIRE_GRACE_SEC
[OUTPUT]: 导出 build_scheduler(config, job, name, log, args, blocking) 与
          run_forever(sched, log, on_start)，把「触发方式二选一 + misfire 宽限 +
          启动时打印下次触发时间」一次装好
[POS]: common 的调度基础设施，三课题共用。各课题的 src/scheduler.py 是薄适配层，
       只决定自己的作业体、作业名前缀与日志组件名，不重复实现调度器装配。
       之所以要抽出来：三个文件的触发配置与启动监听逐行相同（各约 60 行），
       改一处要同步三处，而漏改的那个不会报错，只会在某天少跑一次
[PROTOCOL]: 更新本头后同步检查 CLAUDE.md
"""

import logging
from datetime import datetime
from typing import Callable, Sequence

from apscheduler.events import EVENT_SCHEDULER_STARTED
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger


def _describe(config) -> str:
    """把当前触发配置写成一句人话，供启动日志用。

    cron 模式逐个列出触发时刻，不直接打印 SCHEDULE_CRON_HOURS——
    那个是列表，打印出来是 "[7, 19]"，读日志的人还得自己换算成分。
    """
    minute = config.SCHEDULE_CRON_MINUTE
    if config.SCHEDULE_MODE == "cron":
        times = "、".join(f"{h:02d}:{minute:02d}" for h in config.SCHEDULE_CRON_HOURS)
        return f"每日 {times}"
    return f"每 {config.SCHEDULE_INTERVAL_HOURS} 小时"


def build_scheduler(config, job: Callable, name: str, log: logging.Logger,
                    args: Sequence = (), blocking: bool = True,
                    note: str = ""):
    """构造调度器。

    job     定时任务体。异常必须自己吞掉——抛出会让调度器停掉整个作业
    name    作业名前缀，实际 id 是 `{name}_daily` 或 `{name}_interval`
    args    传给 job 的位置参数（课题一要传站点号）
    note    追加到「调度器已配置」那行日志末尾的补充信息（如「站点 57083」）
    blocking=True  → BlockingScheduler，run_forever 用（脚本常驻）
    blocking=False → BackgroundScheduler，测试或嵌到别的程序里用

    触发方式二选一，由 config.SCHEDULE_MODE 决定：
      "cron"     → 每天固定时刻（config.SCHEDULE_CRON_HOURS）
      "interval" → 固定间隔小时数（config.SCHEDULE_INTERVAL_HOURS）

    misfire_grace_time 一律取 config.MISFIRE_GRACE_SEC：APScheduler 默认只有 1 秒，
    而本项目的单轮采集是 20 秒到 70 分钟，1 秒的宽限等于「一次都不许迟到」。
    """
    sched = BlockingScheduler() if blocking else BackgroundScheduler()
    extra = {"args": list(args)} if args else {}

    if config.SCHEDULE_MODE == "cron":
        # APScheduler 的 hour 参数只接受字符串或列表，不接受元组——
        # 传元组会被 str() 成 "(7, 19)"，报 Unrecognized expression "(7"。
        hours = ",".join(str(h) for h in config.SCHEDULE_CRON_HOURS)
        sched.add_job(
            job, CronTrigger(hour=hours, minute=config.SCHEDULE_CRON_MINUTE),
            id=f"{name}_daily", replace_existing=True, **extra,
            misfire_grace_time=config.MISFIRE_GRACE_SEC,
            coalesce=True,                # 错过多次只补一次，不连发
        )
    else:
        sched.add_job(
            job, IntervalTrigger(hours=config.SCHEDULE_INTERVAL_HOURS),
            id=f"{name}_interval", replace_existing=True, **extra,
            misfire_grace_time=config.MISFIRE_GRACE_SEC, coalesce=True,
        )

    log.info("调度器已配置：%s%s", _describe(config),
             f"，{note}" if note else "")
    return sched


def _print_jobs(sched, log: logging.Logger) -> None:
    """打印作业与下次触发时间。

    只能经 EVENT_SCHEDULER_STARTED 监听器调用，不能直接调：
    APScheduler 3.11 的 `Job.next_run_time` 是 `__slots__` 属性，调度器启动前
    这个槽还没被赋值，直接访问抛 `AttributeError`（实测 `hasattr()` 返回 False，
    不抛——`hasattr` 内部吞掉了这个 AttributeError，所以它能安全用来判断）。
    `start()` 又是阻塞的，所以「启动后、阻塞前」这个时机只能靠事件回调拿到。

    这一行是排查「昨晚该跑的那次到底跑了没有」时唯一能用的证据：
    启动日志只说「配了 7 点」，看不出下一次究竟何时。
    """
    for j in sched.get_jobs():
        try:
            nxt = j.next_run_time
        except AttributeError:
            nxt = None
        log.info("  作业 %s 触发器 %s 下次触发 %s", j.id, j.trigger, nxt or "(待计算)")


def run_forever(sched, log: logging.Logger,
                on_start: Callable[[], None] | None = None) -> None:
    """常驻运行。Ctrl-C 优雅退出，不留僵尸线程。

    on_start 在 start() 之前调用一次，供各课题打自己的启动信息
    （课题三用它报健康状态：上一轮就已经 blocked 时别等到明天才发现）。
    """
    sched.add_listener(lambda ev: _print_jobs(sched, log), EVENT_SCHEDULER_STARTED)
    if on_start is not None:
        on_start()
    log.info("（提示：BlockingScheduler.start() 会阻塞，Ctrl-C 退出）")
    try:
        sched.start()          # 阻塞在这里，直到 Ctrl-C
    except (KeyboardInterrupt, SystemExit):
        log.info("收到退出信号，正在停止调度器…")
        sched.shutdown(wait=False)
        log.info("已停止")


def quiet_apscheduler() -> None:
    """把 APScheduler 自己的 INFO 日志压到 WARNING。

    它默认会把调度内部的心跳混进业务日志文件；作业执行成败我们自己记，
    不需要它复述。
    """
    logging.getLogger("apscheduler").setLevel(logging.WARNING)


def stamp() -> str:
    """日志用的时间戳，三个课题格式统一。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

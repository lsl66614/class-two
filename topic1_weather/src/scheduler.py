"""
[INPUT]: 依赖 apscheduler 的 BlockingScheduler 与 CronTrigger；依赖 main.run_once
[OUTPUT]: 导出 build_scheduler() 与 run_forever()，提供每日定时采集
[POS]: topic1_weather 的调度层。与 main 单向依赖（main 不知道调度的存在），
       保证 run_once 既能被定时器调，也能被 CLI 手工调一次
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import sys
import time
from datetime import datetime
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import main as main_mod


def _job(station: str) -> None:
    """定时任务体。异常必须自己吞掉——抛出会让调度器停掉整个作业。"""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"\n[{stamp}] 定时采集开始 station={station}")
    try:
        res = main_mod.run_once(station)
        best = res["summary"]["best_day"]
        print(f"[{stamp}] 完成，最佳出行日 {best['date']} 评分 {best['score']}")
    except Exception as exc:                                   # noqa: BLE001
        # 采集失败不能让调度器退出：天气接口偶发 5xx，下一轮还要继续跑
        print(f"[{stamp}] [失败] {type(exc).__name__}: {exc}")


def build_scheduler(station: str = config.STATION_ID,
                    blocking: bool = True):
    """构造调度器。

    blocking=True  → BlockingScheduler，run_forever 用（脚本常驻）
    blocking=False → BackgroundScheduler，测试或嵌到别的程序里用

    触发方式二选一，由 config.SCHEDULE_MODE 决定：
      "cron"     → 每天固定时刻（默认 07:00 与 19:00，对应早晚两次出行查询）
      "interval" → 固定间隔小时数（config.SCHEDULE_INTERVAL_HOURS）
    """
    sched = BlockingScheduler() if blocking else BackgroundScheduler()

    if config.SCHEDULE_MODE == "cron":
        # APScheduler 的 hour 参数只接受字符串或列表，不接受元组——
        # 传元组会被 str() 成 "(7, 19)"，报 Unrecognized expression "(7"。
        hours = ",".join(str(h) for h in config.SCHEDULE_CRON_HOURS)
        sched.add_job(
            _job, CronTrigger(hour=hours, minute=config.SCHEDULE_CRON_MINUTE),
            args=[station], id="weather_daily", replace_existing=True,
            misfire_grace_time=600,       # 机器休眠错过触发点时，10 分钟内补跑
            coalesce=True,                # 错过多次只补一次，不连发
        )
        desc = (f"每日 {config.SCHEDULE_CRON_HOURS} 时的 "
                f"{config.SCHEDULE_CRON_MINUTE:02d} 分")
    else:
        sched.add_job(
            _job, IntervalTrigger(hours=config.SCHEDULE_INTERVAL_HOURS),
            args=[station], id="weather_interval", replace_existing=True,
            misfire_grace_time=600, coalesce=True,
        )
        desc = f"每 {config.SCHEDULE_INTERVAL_HOURS} 小时"

    print(f"调度器已配置：{desc}，站点 {station}")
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
        print(f"  作业 {j.id} 触发器 {j.trigger} 下次触发 {nxt or '(待计算)'}")


def run_forever(station: str = config.STATION_ID) -> None:
    """常驻运行。Ctrl-C 优雅退出，不留僵尸线程。"""
    sched = build_scheduler(station, blocking=True)
    print("（提示：BlockingScheduler.start() 会阻塞，Ctrl-C 退出）")
    try:
        sched.start()          # 阻塞在这里，直到 Ctrl-C
    except (KeyboardInterrupt, SystemExit):
        print("\n收到退出信号，正在停止调度器…")
        sched.shutdown(wait=False)
        print("已停止")


if __name__ == "__main__":
    # 支持 `python scheduler.py --once` 立即跑一次（便于验证调度链路，不用等定时点）
    if "--once" in sys.argv:
        _job(config.STATION_ID)
    else:
        run_forever()

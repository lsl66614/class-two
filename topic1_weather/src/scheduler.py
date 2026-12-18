"""
[INPUT]: 依赖 common/scheduler_base 的 build_scheduler/run_forever/quiet_apscheduler/stamp；
         依赖 main.run_once；依赖 logger.setup；依赖 config.STATION_ID 与调度常量
[OUTPUT]: 导出 build_scheduler(station, blocking) 与 run_forever(station)，
          提供每日定时采集
[POS]: topic1_weather 的调度层，**薄适配层**。触发方式、misfire 宽限、
       启动时打印下次触发时间的机制全部在 common/scheduler_base 里，
       本文件只决定「作业体是什么、作业叫什么、日志组件叫什么」。
       与 main 单向依赖（main 不知道调度的存在），保证 run_once 既能被定时器调，
       也能被 CLI 手工调一次
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))

import config
import logger as logger_mod
import main as main_mod
import scheduler_base

log = logger_mod.setup("weather.scheduler")
scheduler_base.quiet_apscheduler()


def _job(station: str) -> None:
    """定时任务体。异常必须自己吞掉——抛出会让调度器停掉整个作业。"""
    stamp = scheduler_base.stamp()
    log.info("定时采集开始 station=%s", station)
    try:
        res = main_mod.run_once(station)
        best = res["summary"]["best_day"]
        log.info("[%s] 完成，最佳出行日 %s 评分 %s", stamp, best["date"], best["score"])
    except Exception as exc:                                   # noqa: BLE001
        # 采集失败不能让调度器退出：天气接口偶发 5xx，下一轮还要继续跑。
        # 用 exception 而非 warning：带堆栈，排查时才知道挂在哪一层。
        log.exception("[%s] 采集失败 %s: %s", stamp, type(exc).__name__, exc)


def build_scheduler(station: str = config.STATION_ID, blocking: bool = True):
    """构造调度器。站点号作为位置参数传给作业体，也写进启动日志。"""
    return scheduler_base.build_scheduler(
        config, _job, "weather", log, args=[station], blocking=blocking,
        note=f"站点 {station}",
    )


def run_forever(station: str = config.STATION_ID) -> None:
    """常驻运行。Ctrl-C 优雅退出，不留僵尸线程。"""
    sched = build_scheduler(station, blocking=True)
    scheduler_base.run_forever(sched, log)


if __name__ == "__main__":
    # 支持 `python scheduler.py --once` 立即跑一次（便于验证调度链路，不用等定时点）
    if "--once" in sys.argv:
        _job(config.STATION_ID)
    else:
        run_forever()

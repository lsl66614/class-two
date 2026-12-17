"""
[INPUT]: 依赖 common/scheduler_base 的 build_scheduler/run_forever/quiet_apscheduler/stamp；
         依赖 main.run_once；依赖 health.describe/is_blocked/record_blocked；
         依赖 logger.setup；依赖 config 的调度常量
[OUTPUT]: 导出 build_scheduler(blocking) 与 run_forever()，提供每日定时采集；
          作业体在失败时把 health 状态打进日志
[POS]: topic3_jd 的调度层，**薄适配层**。触发方式、misfire 宽限、
       启动时打印下次触发时间的机制全部在 common/scheduler_base 里，
       本文件只决定「作业体是什么、作业叫什么、日志组件叫什么」。
       与 main 单向依赖（main 不知道调度的存在），保证 run_once 既能被定时器调，
       也能被 CLI 手工调一次。历史表按采集日去重，因此每天跑一次就够——跑得越勤只是多喂风控
[PROTOCOL]: 更新本头后同步检查 topic3_jd/CLAUDE.md
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))

import config
import health as health_mod
import logger as logger_mod
import main as main_mod
import scheduler_base

log = logger_mod.setup("jd.scheduler")
scheduler_base.quiet_apscheduler()


def run_once_job() -> None:
    """定时任务体。异常必须自己吞掉——抛出会让调度器停掉整个作业。

    京东风控会随时间段变化，某一轮失败是常态，下一轮还要继续跑。
    用 exception 而非 warning：带堆栈，排查时才知道挂在哪一层。

    失败后必须把健康状态打出来：登录态过期时 main 抛 SystemExit，
    日志里只有一行 error，连跑七天就是七行一模一样的 error——
    看不出「已经七天没采到数据」这件事。health 累计失败次数并置 blocked。
    """
    stamp = scheduler_base.stamp()
    log.info("定时采集开始")
    try:
        res = main_mod.run_once()
        log.info("[%s] 完成，在售 %s 款，采集日 %s",
                 stamp, res["item_count"], res["generated_at"][:10])
        log.info("[%s] %s", stamp, health_mod.describe())
    except SystemExit as exc:
        # main 在未登录或风控时 raise SystemExit。这不是崩溃，是明确的"需要人去处理"。
        log.error("[%s] 本轮被挡住：%s", stamp, exc)
        # health 已由 main 内部 record_blocked 记过；这里只负责把它报出来
        if health_mod.is_blocked():
            log.error("[%s] %s", stamp, health_mod.describe())
    except Exception as exc:                                   # noqa: BLE001
        log.exception("[%s] 采集失败 %s: %s", stamp, type(exc).__name__, exc)
        health_mod.record_blocked(f"{type(exc).__name__}: {exc}", kind="error")
        if health_mod.is_blocked():
            log.error("[%s] %s", stamp, health_mod.describe())


def build_scheduler(blocking: bool = True):
    """构造调度器。"""
    return scheduler_base.build_scheduler(
        config, run_once_job, "jd", log, blocking=blocking,
    )


def run_forever() -> None:
    """常驻运行。Ctrl-C 优雅退出，不留僵尸线程。

    启动时先报一次健康状态：如果上一轮就已经 blocked，别等到明天才发现。
    """
    sched = build_scheduler(blocking=True)
    scheduler_base.run_forever(
        sched, log, on_start=lambda: log.info("%s", health_mod.describe()),
    )


if __name__ == "__main__":
    # 支持 `python scheduler.py --once` 立即跑一次（便于验证调度链路，不用等定时点）
    if "--once" in sys.argv:
        run_once_job()
    else:
        run_forever()

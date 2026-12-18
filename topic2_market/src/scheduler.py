"""
[INPUT]: 依赖 common/scheduler_base 的 build_scheduler/run_forever/quiet_apscheduler/stamp；
         依赖 main.run_once 与 main.expand_combos；依赖 logger.setup；
         依赖 config 的调度常量与 DAILY_PROVINCES
[OUTPUT]: 导出 build_scheduler(blocking) 与 run_forever()，提供每日定时采集
[POS]: topic2_market 的调度层，**薄适配层**。触发方式、misfire 宽限、
       启动时打印下次触发时间的机制全部在 common/scheduler_base 里，
       本文件只决定「作业体是什么、作业叫什么、日志组件叫什么」。
       与 main 单向依赖（main 不知道调度的存在），保证 run_once 既能被定时器调，
       也能被 CLI 手工调一次。每日口径取 config.DAILY_PROVINCES（「全国」）
       而非全量 632 组合——全量要 12~14 小时，会跨天并与次日任务撞车
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))

import config
import logger as logger_mod
import main as main_mod
import scheduler_base

log = logger_mod.setup("market.scheduler")
scheduler_base.quiet_apscheduler()


def run_once_job() -> None:
    """定时任务体。异常必须自己吞掉——抛出会让调度器停掉整个作业。

    每日口径取 config.DAILY_PROVINCES（「全国」，苹果 31 + 土豆 48 = 79 组合，
    约 1.5~2 小时）。全量 632 组合要 12~14 小时，会跨天并与次日任务撞车；
    样本量对图表结论没有增益。
    惠农网的 503 是累计配额封禁，某一轮打不满是常态，下一轮还要继续跑。
    用 exception 而非 warning：带堆栈，排查时才知道挂在哪一层。
    """
    stamp = scheduler_base.stamp()
    log.info("定时采集开始（省份口径：%s）", ",".join(config.DAILY_PROVINCES))
    try:
        combos = main_mod.expand_combos(provinces=list(config.DAILY_PROVINCES))
        res = main_mod.run_once(combos)
        log.info("[%s] 完成，清洗后 %s 条，库里累计 %s 行",
                 stamp, res["clean_report"]["clean"], res["db_total_rows"])
    except Exception as exc:                                   # noqa: BLE001
        log.exception("[%s] 采集失败 %s: %s", stamp, type(exc).__name__, exc)


def build_scheduler(blocking: bool = True):
    """构造调度器。"""
    return scheduler_base.build_scheduler(
        config, run_once_job, "market", log, blocking=blocking,
    )


def run_forever() -> None:
    """常驻运行。Ctrl-C 优雅退出，不留僵尸线程。"""
    sched = build_scheduler(blocking=True)
    scheduler_base.run_forever(sched, log)


if __name__ == "__main__":
    # 支持 `python scheduler.py --once` 立即跑一次（便于验证调度链路，不用等定时点）
    if "--once" in sys.argv:
        run_once_job()
    else:
        run_forever()

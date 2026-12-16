"""
[INPUT]: 依赖 config.BASE 定位 logs/ 目录；依赖标准库 logging 的按天切分 handler
[OUTPUT]: 导出 setup(component) —— 配置根 logger，同时输出终端与 logs/YYYY-MM-DD.log，返回 logger
[POS]: topic1_weather 的日志基础设施。main 与 scheduler 各自在启动时调一次，
       之后全项目用 logging.getLogger(__name__) 取子 logger，不直接 print。
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import logging
import sys
from datetime import datetime
from pathlib import Path

import config

LOG_DIR = config.BASE / "logs"

# 终端格式短、文件格式全：终端是给人扫的，文件是事后排查用的
_FMT_TERM = "%(message)s"
_FMT_FILE = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"

_configured = False


def setup(component: str = "weather", level: int = logging.INFO) -> logging.Logger:
    """配置根 logger。重复调用是安全的（幂等），不会叠加 handler。

    为什么不用 TimedRotatingFileHandler：它按"文件创建时间 + 间隔"滚动，
    进程重启后会在同一天再开一个带后缀的文件，日志被拆散。
    这里用"文件名即日期"的方案：handler 在进程启动时按当天日期定名，
    跨天靠 scheduler 的每日任务重新建进程或重新调用 setup 切分；
    课程场景下进程寿命远短于一天，够用且行为可预测。
    """
    global _configured
    root = logging.getLogger()
    if _configured:
        return logging.getLogger(component)

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOG_DIR / f"{datetime.now():%Y-%m-%d}.log"

    root.setLevel(level)

    term = logging.StreamHandler(sys.stdout)
    term.setFormatter(logging.Formatter(_FMT_TERM))
    root.addHandler(term)

    # encoding 必须显式指定：Windows 默认 GBK，中文日志会写成乱码或直接抛 UnicodeEncodeError
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setFormatter(logging.Formatter(_FMT_FILE))
    root.addHandler(fh)

    _configured = True
    log = logging.getLogger(component)
    log.info("日志已启动 → %s", log_file)
    return log

"""
[INPUT]: 依赖 config.BASE 定位 logs/ 目录；依赖标准库 logging 的按天切分 handler
[OUTPUT]: 导出 setup(component) —— 配置根 logger，同时输出终端与 logs/YYYY-MM-DD.log，返回 logger
[POS]: topic1_weather 的日志基础设施。main 与 scheduler 各自在启动时调一次，
       之后全项目用 logging.getLogger(__name__) 取子 logger，不直接 print。
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import logging
import sys
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

import config

LOG_DIR = config.BASE / "logs"

# 终端格式短、文件格式全：终端是给人扫的，文件是事后排查用的
_FMT_TERM = "%(message)s"
_FMT_FILE = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"

# 常驻调度器会跨天运行，文件必须自动切分，不能靠"重启进程换文件名"。
# TimedRotatingFileHandler 按天滚动：跨天时把当前文件改名成 <base>.2026-12-17 并开新文件。
# backupCount=30：日志只留一个月，防止 logs/ 无限膨胀。
_rotating_handler = None


def setup(component: str = "weather", level: int = logging.INFO) -> logging.Logger:
    """配置根 logger。重复调用是安全的（幂等），不会叠加 handler。

    为什么用 TimedRotatingFileHandler 而不是"文件名即日期"：
    scheduler 是常驻进程，跨天后还往启动那天的文件里写，日志被拆错天。
    滚动由 handler 自动完成：午夜后第一条日志触发改名 + 开新文件。
    """
    global _rotating_handler
    root = logging.getLogger()
    if _rotating_handler is not None:
        return logging.getLogger(component)

    LOG_DIR.mkdir(parents=True, exist_ok=True)

    root.setLevel(level)

    term = logging.StreamHandler(sys.stdout)
    term.setFormatter(logging.Formatter(_FMT_TERM))
    root.addHandler(term)

    # encoding 必须显式指定：Windows 默认 GBK，中文日志会写成乱码或直接抛 UnicodeEncodeError
    fh = TimedRotatingFileHandler(LOG_DIR / "weather.log", when="midnight",
                                  backupCount=30, encoding="utf-8")
    fh.setFormatter(logging.Formatter(_FMT_FILE))
    root.addHandler(fh)
    _rotating_handler = fh

    log = logging.getLogger(component)
    log.info("日志已启动 → %s（按天切分，保留 30 天）", LOG_DIR / "weather.log")
    return log

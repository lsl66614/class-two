"""
[INPUT]: 依赖标准库 logging 与 logging.handlers.TimedRotatingFileHandler
[OUTPUT]: 导出 setup(component, log_path, level) —— 装配根 logger 的终端与文件两个 handler，返回具名 logger
[POS]: common 的日志基础设施，三课题共用。各课题的 src/logger.py 是薄适配层，
       只决定自己的日志文件名与组件名，不重复实现 handler 装配
[PROTOCOL]: 更新本头后同步检查 CLAUDE.md
"""

import logging
import sys
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

# 终端格式短、文件格式全：终端是给人扫的，文件是事后排查用的
_FMT_TERM = "%(message)s"
_FMT_FILE = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"

# 常驻调度器会跨天运行，文件必须自动切分，不能靠"重启进程换文件名"。
# TimedRotatingFileHandler 按天滚动：跨天时把当前文件改名成 <base>.2026-12-17 并开新文件。
# backupCount=30：日志只留一个月，防止 logs/ 无限膨胀。
_BACKUP_DAYS = 30

# 已装配的 handler。非 None 即"根 logger 配过了"，重复调用只取 logger，不再叠加 handler。
# 约束：一个进程只写一个日志文件。三课题各自独立进程运行，互不干扰；
# 若将来要在一个进程里同时跑多个课题，得改成按课题建具名 logger 树，不能共用根 logger。
_configured = None


def setup(component: str, log_path: Path, level: int = logging.INFO) -> logging.Logger:
    """配置根 logger 并返回 component 对应的 logger。重复调用是安全的（幂等）。

    为什么用 TimedRotatingFileHandler 而不是"文件名即日期"：
    scheduler 是常驻进程，跨天后还往启动那天的文件里写，日志被拆错天。
    滚动由 handler 自动完成：午夜后第一条日志触发改名 + 开新文件。
    """
    global _configured
    if _configured is not None:
        return logging.getLogger(component)

    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(level)

    term = logging.StreamHandler(sys.stdout)
    term.setFormatter(logging.Formatter(_FMT_TERM))
    root.addHandler(term)

    # encoding 必须显式指定：Windows 默认 GBK，中文日志会写成乱码或直接抛 UnicodeEncodeError
    fh = TimedRotatingFileHandler(log_path, when="midnight",
                                  backupCount=_BACKUP_DAYS, encoding="utf-8")
    fh.setFormatter(logging.Formatter(_FMT_FILE))
    root.addHandler(fh)
    _configured = fh

    log = logging.getLogger(component)
    log.info("日志已启动 → %s（按天切分，保留 %d 天）", log_path, _BACKUP_DAYS)
    return log

"""
[INPUT]: 依赖 common/log_setup 的 setup() 装配 handler；依赖 config.BASE 定位 logs/ 目录
[OUTPUT]: 导出 setup(component) —— 返回 logger，日志同时写终端与 logs/weather.log
[POS]: topic1_weather 的日志适配层。main 与 scheduler 各自在启动时调一次，
       之后全项目用 logging.getLogger(__name__) 取子 logger，不直接 print
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import logging
import sys
from pathlib import Path

import config

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))
import log_setup                                    # noqa: E402

LOG_DIR = config.BASE / "logs"
LOG_FILE = LOG_DIR / "weather.log"


def setup(component: str = "weather", level: int = logging.INFO) -> logging.Logger:
    """装配日志。handler 的装配细节在 common/log_setup，本层只定文件名与组件名。"""
    return log_setup.setup(component, LOG_FILE, level)

"""
[INPUT]: 依赖 config.OUTPUT_DIR 定位状态文件；依赖 json / pathlib 做读写
[OUTPUT]: 导出 record_ok()、record_blocked(reason, kind)、read_status()、is_blocked()
[POS]: topic3_jd 的健康状态层。它解决的问题很具体：
       京东必须登录，未登录时 main 会 raise SystemExit，而 SystemExit 发生在写
       result.json 之前——于是 result.json 停在上次成功那天，调度器看起来「在跑」，
       实际已经空转好几天。
       本层把「为什么没采到」落成独立文件（不依赖 result.json 是否被写过），
       让 stale 判定能区分「调度器死了」与「调度器活着但被登录态挡住」。
[PROTOCOL]: 更新本头后同步检查 topic3_jd/CLAUDE.md
"""

import json
from datetime import datetime
from pathlib import Path

import config

STATUS_FILE = config.OUTPUT_DIR / "run_status.json"

# 连续失败多少次算「需要人工介入」。1 次可能是偶发（浏览器刚启动、Cookie 还没生效），
# 3 次基本可以确认是登录态真的过期了。
BLOCKED_ALERT_THRESHOLD = 3


def _read() -> dict:
    if not STATUS_FILE.exists():
        return {}
    try:
        return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _write(data: dict) -> None:
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    STATUS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                           encoding="utf-8")


def record_ok(item_count: int = 0) -> dict:
    """本轮采集成功。清掉失败计数——恢复了就不该继续报警。"""
    data = {
        "last_ok_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "last_result": "ok",
        "item_count": int(item_count),
        "consecutive_failures": 0,
        "blocked": False,
        "reason": "",
        "kind": "",
    }
    _write(data)
    return data


def record_blocked(reason: str, kind: str = "login") -> dict:
    """本轮被挡住。累计失败次数，达到阈值就置 blocked。

    kind 区分两种挡住的原因，处理方式不同：
      login    → 需要人去浏览器登录，调度器无法自愈
      risk     → 风控，等冷却窗口过去可能自己好
    两者都记 consecutive_failures，但只有 login 会在达到阈值后强制报警。
    """
    prev = _read()
    n = int(prev.get("consecutive_failures") or 0) + 1
    blocked = n >= BLOCKED_ALERT_THRESHOLD
    data = {
        "last_ok_at": prev.get("last_ok_at"),
        "last_result": "blocked",
        "item_count": prev.get("item_count", 0),
        "consecutive_failures": n,
        "blocked": blocked,
        "reason": reason,
        "kind": kind,
        "blocked_since": prev.get("blocked_since") or (
            datetime.now().strftime("%Y-%m-%d %H:%M:%S") if blocked else None),
        "last_attempt_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    _write(data)
    return data


def read_status() -> dict:
    """供 result.json 与调度器读取。文件不存在时返回「无记录」，不猜。"""
    data = _read()
    if not data:
        return {"blocked": False, "last_result": "unknown",
                "consecutive_failures": 0, "reason": "",
                "note": "尚无运行记录"}
    return data


def is_blocked() -> bool:
    return bool(read_status().get("blocked"))


def describe() -> str:
    """给日志用的一句话。"""
    st = read_status()
    if st.get("last_result") == "unknown":
        return "运行状态：无记录"
    if st.get("blocked"):
        return (f"运行状态：已连续失败 {st['consecutive_failures']} 次"
                f"（{st.get('kind')}），{st.get('reason')}"
                f"——需人工处理，调度器不会自愈")
    if st.get("last_result") == "ok":
        return f"运行状态：正常，上次成功 {st.get('last_ok_at')}"
    return (f"运行状态：本次失败 {st['consecutive_failures']} 次"
            f"（未达报警阈值 {BLOCKED_ALERT_THRESHOLD}）")

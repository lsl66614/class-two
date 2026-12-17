"""
[INPUT]: 依赖同目录 src/health 的 record_ok/record_blocked/read_status；依赖临时目录隔离，不碰 output/run_status.json
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_health.py
[POS]: topic3_jd 健康状态层的回归测试。核心用例是"连续失败达到阈值才置 blocked"
       与"成功一次就清掉计数"——这两条决定报警是"真报警"还是"天天响"
[PROTOCOL]: 更新本头后同步检查 topic3_jd/CLAUDE.md
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config  # noqa: E402

# 隔离：状态文件指到临时目录，绝不写生产 output/run_status.json
_tmp = Path(tempfile.mkdtemp())
config.OUTPUT_DIR = _tmp / "output"
config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

import health  # noqa: E402

health.STATUS_FILE = config.OUTPUT_DIR / "run_status.json"

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def reset() -> None:
    try:
        health.STATUS_FILE.unlink()
    except FileNotFoundError:
        pass


print("=" * 60)
print("健康状态层测试")
print("=" * 60)

# ---------------------------------------------------------------
print("\n[1] 无记录时按「未知」处理，不猜")
# ---------------------------------------------------------------
reset()
st = health.read_status()
check("无文件时 last_result=unknown", st["last_result"] == "unknown")
check("无文件时不判 blocked", st["blocked"] is False)
check("无文件时失败计数为 0", st["consecutive_failures"] == 0)
check("describe 给出无记录", "无记录" in health.describe())

# ---------------------------------------------------------------
print("\n[2] 成功一次就清掉失败计数")
# ---------------------------------------------------------------
reset()
health.record_blocked("登录过期", kind="login")
health.record_blocked("登录过期", kind="login")
check("两次失败后计数为 2", health.read_status()["consecutive_failures"] == 2)
health.record_ok(item_count=278)
st = health.read_status()
check("成功后计数归零", st["consecutive_failures"] == 0)
check("成功后不再 blocked", st["blocked"] is False)
check("成功后记录款数", st["item_count"] == 278)
check("成功后保留 last_ok_at", bool(st["last_ok_at"]))
check("describe 报告正常", "正常" in health.describe())

# ---------------------------------------------------------------
print("\n[3] 连续失败达到阈值才报警")
# ---------------------------------------------------------------
reset()
health.record_blocked("登录过期", kind="login")
check("1 次失败不报警", health.read_status()["blocked"] is False,
      "偶发失败不该天天响")
check("describe 说明未达阈值", "未达报警阈值" in health.describe())
health.record_blocked("登录过期", kind="login")
check("2 次失败仍不报警", health.read_status()["blocked"] is False)
health.record_blocked("登录过期", kind="login")
st = health.read_status()
check("3 次失败置 blocked", st["blocked"] is True)
check("blocked 时记 blocked_since", bool(st["blocked_since"]))
check("is_blocked 与 read_status 一致", health.is_blocked() is True)
check("describe 提示需人工", "需人工处理" in health.describe())
check("describe 说明调度器不会自愈", "不会自愈" in health.describe())

# ---------------------------------------------------------------
print("\n[4] 失败类型要能区分")
# ---------------------------------------------------------------
reset()
health.record_blocked("风控拦截", kind="risk")
check("kind 记为 risk", health.read_status()["kind"] == "risk")
reset()
health.record_blocked("未检测到登录态", kind="login")
check("kind 记为 login", health.read_status()["kind"] == "login")

# ---------------------------------------------------------------
print("\n[5] 成功保留上次成功时间")
# ---------------------------------------------------------------
reset()
health.record_ok(item_count=100)
first_ok = health.read_status()["last_ok_at"]
health.record_blocked("登录过期", kind="login")
st = health.read_status()
check("失败不清掉 last_ok_at", st["last_ok_at"] == first_ok,
      "上次成功的时间是判断「多久没采到」的唯一依据")
check("失败后 last_result=blocked", st["last_result"] == "blocked")

# ---------------------------------------------------------------
print("\n[6] 损坏文件不崩")
# ---------------------------------------------------------------
reset()
health.STATUS_FILE.write_text("{ 不是合法 JSON", encoding="utf-8")
st = health.read_status()
check("损坏时按 unknown 处理", st["last_result"] == "unknown")
check("损坏时不抛异常", True)
health.record_ok(item_count=1)
check("损坏后能覆盖写入", health.read_status()["last_result"] == "ok")

print("\n" + "=" * 60)
print(f"===== {PASS} 通过 / {FAIL} 失败 =====")
print("=" * 60)
sys.exit(0 if FAIL == 0 else 1)

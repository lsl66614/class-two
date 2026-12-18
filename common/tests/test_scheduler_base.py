"""
[INPUT]: 依赖 common/scheduler_base 的 build_scheduler/run_forever/_describe；
         依赖三个课题 src/config 的调度常量（用 sys.path 逐个加载后比对）
[OUTPUT]: 纯 assert 脚本。直接运行：python common/tests/test_scheduler_base.py
[POS]: common 调度基础设施的回归测试。核心是「三个课题的触发时刻、宽限时长、作业 id
       不能互相串味」——这三项是按课题特性逐个定的（600 / 7200 / 1800 秒），
       写错了不会报错，只会在某个深夜少跑一次采集，事后查不出来。
       全部用 BackgroundScheduler 在内存里装配，不启动、不联网。
[PROTOCOL]: 更新本头后同步检查 CLAUDE.md
"""

import importlib.util
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "common"))

# Windows 控制台默认 GBK，管道里输出中文会变成乱码或抛 UnicodeEncodeError。
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import scheduler_base   # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def load_config(topic: str):
    """按文件路径加载课题的 config，避免三个同名模块在 sys.modules 里互相覆盖。"""
    path = ROOT / topic / "src" / "config.py"
    spec = importlib.util.spec_from_file_location(f"_cfg_{topic}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _noop(*a, **kw):
    pass


class _Recorder(logging.Handler):
    """收集日志文本，用来断言「配置了什么」这句话真的进了日志。"""

    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def make_log():
    log = logging.getLogger("test.scheduler_base")
    log.setLevel(logging.INFO)
    log.handlers = [_Recorder()]
    return log


# ============================================================
# 1. 三个课题的 cron 装配互不串味
# ============================================================
print("\n[1] 三个课题的 cron 装配")
EXPECT = {
    # topic: (作业名前缀, 期望作业 id, 期望小时串, 期望宽限秒, 期望日志文案)
    "topic1_weather": ("weather", "weather_daily", "7,19", 600, "每日 07:00、19:00"),
    "topic2_market": ("market", "market_daily", "10", 7200, "每日 10:00"),
    "topic3_jd": ("jd", "jd_daily", "9", 1800, "每日 09:00"),
}
for topic, (name, want_id, want_hours, want_grace, want_desc) in EXPECT.items():
    cfg = load_config(topic)
    log = make_log()
    sched = scheduler_base.build_scheduler(cfg, _noop, name, log, blocking=False)
    jobs = sched.get_jobs()
    check(f"{topic} 只装配 1 个作业", len(jobs) == 1, f"实际 {len(jobs)}")
    j = jobs[0]
    check(f"{topic} 作业 id = {want_id}", j.id == want_id, f"实际 {j.id}")
    check(f"{topic} cron hour = {want_hours}",
          f"hour='{want_hours}'" in str(j.trigger), f"实际 {j.trigger}")
    check(f"{topic} misfire 宽限 = {want_grace}", j.misfire_grace_time == want_grace,
          f"实际 {j.misfire_grace_time}")
    check(f"{topic} coalesce 已开", j.coalesce is True, f"实际 {j.coalesce}")
    check(f"{topic} 启动日志文案 = {want_desc}",
          any(want_desc in line for line in log.handlers[0].lines),
          f"实际 {log.handlers[0].lines}")

# 宽限不能三个课题一样：它必须跟着单轮耗时走
gr = {t: load_config(t).MISFIRE_GRACE_SEC for t in EXPECT}
check("宽限随单轮耗时分化（课题二最长）",
      gr["topic2_market"] > gr["topic3_jd"] > gr["topic1_weather"],
      f"实际 {gr}")
check("宽限都远大于 APScheduler 默认 1 秒",
      all(v >= 60 for v in gr.values()), f"实际 {gr}")


# ============================================================
# 2. interval 模式
# ============================================================
print("\n[2] interval 模式")
cfg = load_config("topic2_market")
cfg.SCHEDULE_MODE = "interval"
log = make_log()
sched = scheduler_base.build_scheduler(cfg, _noop, "market", log, blocking=False)
j = sched.get_jobs()[0]
check("interval 模式作业 id 后缀改为 _interval", j.id == "market_interval", f"实际 {j.id}")
check("interval 触发器按小时数", "interval" in str(j.trigger), f"实际 {j.trigger}")
check("interval 模式同样带宽限", j.misfire_grace_time == cfg.MISFIRE_GRACE_SEC,
      f"实际 {j.misfire_grace_time}")
check("interval 模式日志文案", any("每 24 小时" in l for l in log.handlers[0].lines),
      f"实际 {log.handlers[0].lines}")


# ============================================================
# 3. 位置参数透传（课题一要传站点号）
# ============================================================
print("\n[3] 位置参数透传")
cfg = load_config("topic1_weather")
log = make_log()
sched = scheduler_base.build_scheduler(cfg, _noop, "weather", log,
                                       args=[cfg.STATION_ID], blocking=False)
j = sched.get_jobs()[0]
check("站点号进了 args", list(j.args) == [cfg.STATION_ID], f"实际 {list(j.args)}")

sched2 = scheduler_base.build_scheduler(cfg, _noop, "weather", log, blocking=False)
check("不传 args 时为空", list(sched2.get_jobs()[0].args) == [],
      f"实际 {list(sched2.get_jobs()[0].args)}")

log = make_log()
scheduler_base.build_scheduler(cfg, _noop, "weather", log,
                               args=[cfg.STATION_ID], blocking=False,
                               note=f"站点 {cfg.STATION_ID}")
check("note 拼进启动日志", any(f"站点 {cfg.STATION_ID}" in l for l in log.handlers[0].lines),
      f"实际 {log.handlers[0].lines}")

log = make_log()
scheduler_base.build_scheduler(cfg, _noop, "weather", log, blocking=False)
check("不传 note 时不留空逗号",
      any(l.endswith("小时") or l.endswith("19:00") for l in log.handlers[0].lines),
      f"实际 {log.handlers[0].lines}")


# ============================================================
# 4. _describe 不把列表原样打出来
# ============================================================
print("\n[4] 触发描述文案")
cfg = load_config("topic1_weather")
desc = scheduler_base._describe(cfg)
check("多时刻逐个列成 HH:MM", desc == "每日 07:00、19:00", f"实际 {desc!r}")
check("不出现列表的方括号", "[" not in desc and "(" not in desc, f"实际 {desc!r}")

cfg2 = load_config("topic3_jd")
check("单时刻补零", scheduler_base._describe(cfg2) == "每日 09:00",
      f"实际 {scheduler_base._describe(cfg2)!r}")


# ============================================================
# 5. 启动监听器：start() 之后才有 next_run_time
# ============================================================
print("\n[5] 启动监听器")
import threading
import time

cfg = load_config("topic1_weather")
log = make_log()
sched = scheduler_base.build_scheduler(cfg, _noop, "weather", log, blocking=False)

# 启动前读 next_run_time 必须抛 AttributeError——这是「只能在监听器里打印」的原因
try:
    _ = sched.get_jobs()[0].next_run_time
    raised = False
except AttributeError:
    raised = True
check("启动前读 next_run_time 抛 AttributeError", raised)

# hasattr 不抛、返回 False（常被误传成「也会抛」，用它锁住真实行为）
check("hasattr 不抛、返回 False", hasattr(sched.get_jobs()[0], "next_run_time") is False)

threading.Thread(
    target=lambda: scheduler_base.run_forever(sched, log), daemon=True,
).start()
time.sleep(0.5)
lines = log.handlers[0].lines
check("监听器打出了「下次触发」", any("下次触发" in l for l in lines), f"实际 {lines}")
check("下次触发时间不是待计算占位",
      any("下次触发" in l and "(待计算)" not in l for l in lines), f"实际 {lines}")
check("打了 Ctrl-C 提示", any("Ctrl-C" in l for l in lines), f"实际 {lines}")
try:
    sched.shutdown(wait=False)
except Exception:
    pass


# ============================================================
# 6. on_start 回调
# ============================================================
print("\n[6] on_start 回调")
cfg = load_config("topic3_jd")
log = make_log()
sched = scheduler_base.build_scheduler(cfg, _noop, "jd", log, blocking=False)
hits = []
threading.Thread(target=lambda: scheduler_base.run_forever(
    sched, log, on_start=lambda: hits.append(1)), daemon=True).start()
time.sleep(0.5)
check("on_start 被调用一次", len(hits) == 1, f"实际 {len(hits)} 次")
try:
    sched.shutdown(wait=False)
except Exception:
    pass


print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

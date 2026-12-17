"""
[INPUT]: 依赖同目录 fetcher 的 _get_json/BusinessError；依赖 config 的重试次数
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_fetcher.py
[POS]: topic1_weather 采集层的回归测试。核心是"业务错误不重试、网络错误要重试"——
       这个区别决定站点号写错时是打 1 次接口还是打 3 次，直接影响 WAF 风险。
       全部用桩替换 requests，不联网。
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import sys
from pathlib import Path

import requests as _rq

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config    # noqa: E402
import fetcher   # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


# 测试期间把冷却压到 0：本文件验证的是重试逻辑，不是限速。
# 限速本身由 config.COOLDOWN_SEC 保证，改了这里不影响生产。
_orig_cooldown = config.COOLDOWN_SEC
config.COOLDOWN_SEC = 0
fetcher._last_request_at = 0.0


class _FakeResp:
    def __init__(self, payload=None, status=200, json_exc=None):
        self._payload = payload
        self.status_code = status
        self._json_exc = json_exc

    def raise_for_status(self):
        if self.status_code >= 400:
            raise _rq.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        if self._json_exc:
            raise self._json_exc
        return self._payload


def _patch(seq):
    """把 requests.get 换成按顺序返回 seq 的桩，并记录调用次数。"""
    calls = {"n": 0}

    def fake_get(url, params=None, headers=None, timeout=None):
        i = min(calls["n"], len(seq) - 1)
        calls["n"] += 1
        item = seq[i]
        if isinstance(item, Exception):
            raise item
        return item

    fetcher.requests.get = fake_get
    fetcher._last_request_at = 0.0
    return calls


# ============================================================
# 1. 业务错误不重试：只打 1 次接口
# ============================================================
print("\n[1] 业务错误不重试")

# code=1 表示业务失败（站点号无效）
calls = _patch([_FakeResp({"code": 1, "msg": "station not found", "data": None})])
try:
    fetcher.fetch_forecast("00000")
    raised = None
except Exception as exc:                                        # noqa: BLE001
    raised = exc
check("code != 0 抛 BusinessError", isinstance(raised, fetcher.BusinessError),
      f"实际 {type(raised).__name__}")
check("BusinessError 只请求 1 次（不重试）", calls["n"] == 1, f"实际请求 {calls['n']} 次")
check("BusinessError 仍是 ValueError 子类（兼容旧调用方）",
      isinstance(raised, ValueError))

# data 为空同样不重试
calls = _patch([_FakeResp({"code": 0, "msg": "success", "data": None})])
try:
    fetcher.fetch_forecast("00000")
except fetcher.BusinessError:
    pass
check("data 为空也只请求 1 次", calls["n"] == 1, f"实际请求 {calls['n']} 次")


# ============================================================
# 2. 网络错误要重试：打满 RETRY_TIMES 次
# ============================================================
print("\n[2] 网络错误重试")
calls = _patch([_rq.ConnectionError("boom")])
try:
    fetcher.fetch_forecast()
except _rq.ConnectionError:
    pass
check(f"连接失败重试满 {config.RETRY_TIMES} 次", calls["n"] == config.RETRY_TIMES,
      f"实际请求 {calls['n']} 次")

calls = _patch([_FakeResp(status=503)])
try:
    fetcher.fetch_forecast()
except _rq.HTTPError:
    pass
check(f"HTTP 503 重试满 {config.RETRY_TIMES} 次", calls["n"] == config.RETRY_TIMES,
      f"实际请求 {calls['n']} 次")

# JSON 解析失败也是网络/服务端问题，要重试
calls = _patch([_FakeResp(json_exc=ValueError("no json"))])
try:
    fetcher.fetch_forecast()
except ValueError as exc:
    # 注意：ValueError 是 BusinessError 的父类，这里必须确认不是 BusinessError
    check("JSON 解析失败抛的不是 BusinessError", not isinstance(exc, fetcher.BusinessError),
          f"实际 {type(exc).__name__}")
check(f"JSON 解析失败重试满 {config.RETRY_TIMES} 次", calls["n"] == config.RETRY_TIMES,
      f"实际请求 {calls['n']} 次")


# ============================================================
# 3. 失败后恢复：第二次成功就返回，不再多打
# ============================================================
print("\n[3] 失败后恢复")
calls = _patch([
    _rq.ConnectionError("boom"),
    _FakeResp({"code": 0, "msg": "success",
               "data": {"location": {"name": "郑州"}, "daily": [{"date": "2026-12-18"}]}}),
])
out = fetcher.fetch_forecast()
check("第一次失败第二次成功", out["location"]["name"] == "郑州", f"实际 {out}")
check("成功后不再继续请求", calls["n"] == 2, f"实际请求 {calls['n']} 次")


# ============================================================
# 4. 正常路径
# ============================================================
print("\n[4] 正常路径")
calls = _patch([_FakeResp({"code": 0, "msg": "success",
                           "data": {"location": {"name": "郑州"}, "daily": []}})])
out = fetcher.fetch_forecast()
check("正常返回 data 节点", out["location"]["name"] == "郑州", f"实际 {out}")
check("正常路径只请求 1 次", calls["n"] == 1, f"实际请求 {calls['n']} 次")


config.COOLDOWN_SEC = _orig_cooldown
print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

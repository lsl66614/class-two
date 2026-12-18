"""
[INPUT]: 依赖 src/fetcher 的 crawl/_get_html 与 src/main 的 run_once；用假 fetch_page、
         假 requests.get 与假 crawl 替换真实网络；数据库/断点/输出目录全部指到临时路径
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_fetcher_resilience.py
[POS]: 采集层健壮性（2026-12-18 补）的回归测试。四条缺陷的共同后果是「一页卡死整轮」
       或「改版被静默吞掉」：网络中断没有上限（实测连试 38 次）、HTTPError 被当网络错误、
       structure_changed 与 no_data 混成一个词、断点 resume 不带 got。
       [8] 是 12-19 补的续抓 reached_total：already_got 不参与比较会多打一页并被记成 no_data。
       本文件用桩把每条路径钉死——不依赖真实网络，也不碰生产库。
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import json
import logging
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT.parent / "common"))

# 先换掉 logger.setup，再 import main——main 在模块级就 setup("market.main")，
# 不拦的话测试日志会写进真实的 logs/market.log
import logger as logger_mod  # noqa: E402

logger_mod.setup = lambda name: logging.getLogger(name)

import config  # noqa: E402

_tmp = Path(tempfile.mkdtemp())
config.DSN = f"sqlite:///{(_tmp / 'resilience.db').as_posix()}"
config.OUTPUT_DIR = _tmp / "output"
config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

import requests  # noqa: E402

import checkpoint  # noqa: E402

checkpoint.CKPT_DIR = _tmp / ".checkpoint"
checkpoint.STATE_FILE = checkpoint.CKPT_DIR / "state.json"
checkpoint.ROWS_FILE = checkpoint.CKPT_DIR / "rows.jsonl"

import fetcher  # noqa: E402
import main  # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def reset_checkpoint() -> None:
    for p in (checkpoint.STATE_FILE, checkpoint.ROWS_FILE):
        try:
            p.unlink()
        except FileNotFoundError:
            pass


def make_rows(breed: str, n: int, tag: str = "") -> list[dict]:
    """造 n 条可入库的假报价。place 带序号+tag——同批里不能有重复 place（唯一键会撞）。"""
    counties = ["沂南县", "莒南县", "临沭县", "郯城县", "费县"]
    return [{
        "trade_date": "2026-12-18", "product": breed,
        "place": f"山东临沂市{counties[i % len(counties)]}{i}号{tag}",
        "price_raw": f"{6.0 + i * 0.5:.2f}元/公斤",
        "page": 1, "category": "苹果",
        "breed_filter": breed, "province_filter": "全国",
    } for i in range(n)]


def combo(breed: str, bid: int = 1) -> dict:
    return {"category": "苹果", "breed": breed, "breed_id": bid,
            "prov": "全国", "prov_id": 0}


# ---------------------------------------------------------------
print("=" * 60)
print("[1] crawl 的 stop_reason 映射（假 fetch_page，不联网）")
print("=" * 60)

_orig_fetch_page = fetcher.fetch_page


def crawl_with(fake):
    fetcher.fetch_page = fake
    try:
        return fetcher.crawl("苹果", 2001636, "测试", 1, "全国", 0, max_pages=2)
    finally:
        fetcher.fetch_page = _orig_fetch_page


r = crawl_with(lambda *a: ([], None, False))
check("0 条且无声明总数 → structure_changed（不再混进 no_data）",
      r["stop_reason"] == "structure_changed", f"实际 {r['stop_reason']}")
r = crawl_with(lambda *a: ([], 0, False))
check("0 条且声明 0 条 → 仍为 no_data（平台确认无行情）",
      r["stop_reason"] == "no_data", f"实际 {r['stop_reason']}")
r = crawl_with(lambda *a: ([], None, True))
check("登录墙优先于 structure_changed", r["stop_reason"] == "login_wall")


def raise_fn(exc):
    def f(*a):
        raise exc
    return f


r = crawl_with(raise_fn(requests.HTTPError("404 Client Error")))
check("HTTPError → http_error（不再当 network_error）",
      r["stop_reason"] == "http_error", f"实际 {r['stop_reason']}")
r = crawl_with(raise_fn(requests.ConnectionError("reset")))
check("ConnectionError → network_error 不变", r["stop_reason"] == "network_error")
r = crawl_with(raise_fn(fetcher.RateLimited("503 配额封禁")))
check("RateLimited → rate_limited", r["stop_reason"] == "rate_limited")
r = crawl_with(raise_fn(fetcher.BudgetExhausted("预算 9 已用完")))
check("BudgetExhausted 单独记 → budget_exhausted（不再混进 rate_limited）",
      r["stop_reason"] == "budget_exhausted", f"实际 {r['stop_reason']}")

# ---------------------------------------------------------------
print("\n[2] _get_html：429 归 RateLimited；HTTPError 不重试")
print("=" * 60)


class FakeResp:
    def __init__(self, code: int):
        self.status_code = code
        self.encoding = None
        self.text = "<html></html>"

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Client Error")


_get_calls = {"n": 0, "code": 200}
_orig_get = fetcher.requests.get


def fake_get(url, **kw):
    _get_calls["n"] += 1
    return FakeResp(_get_calls["code"])


fetcher.requests.get = fake_get


def hit(code: int):
    """打一次 _get_html（预算给足），返回 (异常, 请求次数)。"""
    _get_calls["n"] = 0
    _get_calls["code"] = code
    fetcher.reset_budget(50)
    try:
        fetcher._get_html("http://example.invalid/x")
        return None, _get_calls["n"]
    except Exception as e:                    # noqa: BLE001 — 测试要看异常类型
        return e, _get_calls["n"]


try:
    e, n = hit(429)
    check("429 → RateLimited（与 503 同路）", isinstance(e, fetcher.RateLimited), repr(e))
    check("429 不重试，只打 1 次请求", n == 1, f"实际 {n} 次")
    e, n = hit(503)
    check("503 → RateLimited 不变", isinstance(e, fetcher.RateLimited), repr(e))
    e, n = hit(404)
    check("404 → HTTPError（tenacity 不重试）", isinstance(e, requests.HTTPError), repr(e))
    check("404 只打 1 次请求（不再烧 3 份预算）", n == 1, f"实际 {n} 次")
    e, n = hit(200)
    check("200 正常返回文本", e is None and n == 1)
finally:
    fetcher.requests.get = _orig_get

# ---------------------------------------------------------------
print("\n[3] run_once：连续网络中断达到上限就停，断点保留")
print("=" * 60)

COMBOS2 = [combo("甲"), combo("乙", 2)]
_orig_crawl = fetcher.crawl
_orig_sleep = time.sleep
seen: list[str] = []


def fake_network(*a, **k):
    seen.append(a[2])
    return {"rows": [], "declared_total": None,
            "stop_reason": "network_error", "pages": 0}


reset_checkpoint()
fetcher.crawl = fake_network
time.sleep = lambda s: None
try:
    res = main.run_once(combos=COMBOS2, max_pages=1, budget=9, cooldown=0)
finally:
    fetcher.crawl = _orig_crawl
    time.sleep = _orig_sleep

cs = res["combo_summary"]
check(f"连续网络中断 {config.NETWORK_MAX_RETRIES} 次就退出（不是无限重试）",
      len(seen) == config.NETWORK_MAX_RETRIES, f"实际 {len(seen)} 次")
check("interrupted 标记写进 combo_summary", cs.get("interrupted") is True)
check("网络重试不算「轮」→ rounds 没被撑大", cs.get("rounds") == 1,
      f"实际 rounds={cs.get('rounds')}")
check("断点没被 purge（下次才能续抓）", checkpoint.STATE_FILE.exists())
st = json.loads(checkpoint.STATE_FILE.read_text(encoding="utf-8"))
entry = st["resume"].get("苹果|甲|全国")
check("resume 条目是 dict（带 got/declared/pages）",
      isinstance(entry, dict) and entry.get("page") == 1, str(entry))
check("resume 条目带上了 got=0 等进度字段",
      isinstance(entry, dict) and entry.get("got") == 0
      and "declared" in entry and "pages" in entry, str(entry))
check("combo_report 里该组合的 stop_reason=network_error",
      res["combos"][0]["stop_reason"] == "network_error")

# ---------------------------------------------------------------
print("\n[4] run_once：连续 structure_changed 达到上限就停")
print("=" * 60)

COMBOS4 = [combo("甲"), combo("乙", 2), combo("丙", 3), combo("丁", 4)]
seen.clear()


def fake_struct(*a, **k):
    seen.append(a[2])
    return {"rows": [], "declared_total": None,
            "stop_reason": "structure_changed", "pages": 1}


reset_checkpoint()
fetcher.crawl = fake_struct
time.sleep = lambda s: None
try:
    res = main.run_once(combos=COMBOS4, max_pages=1, budget=9, cooldown=0)
finally:
    fetcher.crawl = _orig_crawl
    time.sleep = _orig_sleep

cs = res["combo_summary"]
check(f"连续 {config.STRUCTURE_MAX_STREAK} 个 structure_changed 就退出",
      len(seen) == config.STRUCTURE_MAX_STREAK, f"实际 {len(seen)} 次")
check("combo_summary 记了 combos_structure_changed",
      cs.get("combos_structure_changed") == config.STRUCTURE_MAX_STREAK,
      str(cs.get("combos_structure_changed")))
check("interrupted=True", cs.get("interrupted") is True)
check("断点保留", checkpoint.STATE_FILE.exists())

# ---------------------------------------------------------------
print("\n[5] run_once：http_error 跳过该组合、不重试、有计数")
print("=" * 60)

seen.clear()


def fake_http(*a, **k):
    seen.append(a[2])
    if a[2] == "甲":
        return {"rows": [], "declared_total": None,
                "stop_reason": "http_error", "pages": 1}
    return {"rows": make_rows("乙", 2), "declared_total": 2,
            "stop_reason": "reached_total", "pages": 1}


reset_checkpoint()
fetcher.crawl = fake_http
time.sleep = lambda s: None
try:
    res = main.run_once(combos=COMBOS2, max_pages=1, budget=9, cooldown=0)
finally:
    fetcher.crawl = _orig_crawl
    time.sleep = _orig_sleep

cs = res["combo_summary"]
check("http_error 的组合被跳过、后面的组合照常采", seen == ["甲", "乙"], f"实际 {seen}")
check("combo_summary 有 combos_http_error", cs.get("combos_http_error") == 1)
check("http_error 不影响 interrupted（不算提前退出）", cs.get("interrupted") is False)
check("http_error 组合保留 got=0 的记录",
      any(c["breed"] == "甲" and c["stop_reason"] == "http_error" for c in res["combos"]))

# ---------------------------------------------------------------
print("\n[6] run_once：重启后 resume 的 got 能接上（不是只算重启后的部分）")
print("=" * 60)

reset_checkpoint()
day = datetime.now().strftime("%Y-%m-%d")
key = checkpoint.combo_key(COMBOS2[0])
ck = checkpoint.RunCheckpoint.load_or_new(day)
ck.append_rows(make_rows("甲", 15))
ck.mark_resume(key, 2, meta={"got": 15, "declared": 17, "pages": 1})

seen_start: list[int] = []


def fake_resume(*a, **k):
    seen_start.append(k.get("start_page", 1))
    return {"rows": make_rows("甲", 2, tag="尾"), "declared_total": 17,
            "stop_reason": "reached_total", "pages": 2}


fetcher.crawl = fake_resume
time.sleep = lambda s: None
try:
    res = main.run_once(combos=COMBOS2[:1], max_pages=2, budget=9, cooldown=0)
finally:
    fetcher.crawl = _orig_crawl
    time.sleep = _orig_sleep

rec = res["combos"][0]
check("续抓从断点页开始（start_page=2）", seen_start == [2], f"实际 {seen_start}")
check("got 接上了断点里的 15 条（15+2=17）", rec["got"] == 17, f"实际 {rec['got']}")
check("declared 仍为 17", rec["declared"] == 17, f"实际 {rec['declared']}")
check("完成后断点被清除（续抓的使命结束）", not checkpoint.STATE_FILE.exists())

# ---------------------------------------------------------------
print("\n[7] 旧格式 resume（只存 int 页码）仍能读")
print("=" * 60)

reset_checkpoint()
checkpoint.CKPT_DIR.mkdir(parents=True, exist_ok=True)
checkpoint.STATE_FILE.write_text(json.dumps({
    "day": day, "round": 1, "done": {}, "resume": {key: 2}, "flushed": 0,
}, ensure_ascii=False), encoding="utf-8")
ck_old = checkpoint.RunCheckpoint.load_or_new(day)
check("旧格式 int 页码 → start_page 仍是 2", ck_old.start_page(key) == 2)
check("旧格式没有 resume_meta → 返回空 dict", ck_old.resume_meta(key) == {})

# ---------------------------------------------------------------
print("\n[8] 续抓的 reached_total：already_got 要算进去（12-18 青苹果的教训）")
print("=" * 60)

reset_checkpoint()
ck = checkpoint.RunCheckpoint.load_or_new(day)
ck.append_rows(make_rows("甲", 15))
ck.mark_resume(key, 2, meta={"got": 15, "declared": 17, "pages": 1})

pages_seen: list[int] = []


def fake_pages(cat_id, breed_id, prov_id, page):
    pages_seen.append(page)
    if page == 2:
        return make_rows("甲", 2, tag="尾"), 17, False
    return [], 17, False            # 第 3 页不该被请求：15+2 已经收满 17


fetcher.fetch_page = fake_pages
time.sleep = lambda s: None
try:
    res = main.run_once(combos=COMBOS2[:1], max_pages=5, budget=9, cooldown=0)
finally:
    fetcher.fetch_page = _orig_fetch_page
    time.sleep = _orig_sleep

rec = res["combos"][0]
check("续抓只请求断点那一页（不多打 p3）", pages_seen == [2], f"实际 {pages_seen}")
check("already_got(15) + 2 = 17 → reached_total（不再是 no_data）",
      rec["stop_reason"] == "reached_total", f"实际 {rec['stop_reason']}")
check("pages 只到 2", rec["pages"] == 2, f"实际 {rec['pages']}")

print("\n" + "=" * 60)
print(f"===== {PASS} 通过 / {FAIL} 失败 =====")
print("=" * 60)
sys.exit(0 if FAIL == 0 else 1)

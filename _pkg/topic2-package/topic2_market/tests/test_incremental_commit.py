"""
[INPUT]: 依赖 src/main.py 的 run_once、src/checkpoint.py 的 commit 游标；
         用 monkeypatch 把 fetcher.crawl 换成假数据、config.DSN 与断点目录换成临时路径，
         全程不联网、不碰 data/market.db、不污染 logs/market.log
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_incremental_commit.py
[POS]: 增量入库（2026-12-18 加）的端到端回归测试。
       要证明的只有一件事：采集中途进程崩溃时，**已经采完的组合的数据已经在库里**——
       这是旧实现（整轮跑完才 upsert）做不到的，也是这个改动存在的全部理由。
       test_checkpoint.py 测的是游标类本身，测不到 main 的接线，两边不可替代。
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import logging
import sqlite3
import sys
import tempfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT.parent / "common"))

# 先换掉 logger.setup，再 import main——main 在模块级就 setup("market.main")，
# 不拦的话测试日志会写进真实的 logs/market.log
import logger as logger_mod  # noqa: E402

logger_mod.setup = lambda name: logging.getLogger(name)

import config  # noqa: E402

# 隔离四件套：数据库、断点目录、输出目录都指到临时路径。
# 输出目录必须换——run_once 结尾会写 result.json 与九张图，
# 不换的话跑一次测试就把交付包里的 output/ 覆盖成 12 行的假数据。
_tmp = Path(tempfile.mkdtemp())
config.DSN = f"sqlite:///{(_tmp / 'test.db').as_posix()}"
config.OUTPUT_DIR = _tmp / "output"
config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

import checkpoint  # noqa: E402

checkpoint.CKPT_DIR = _tmp / ".checkpoint"
checkpoint.STATE_FILE = checkpoint.CKPT_DIR / "state.json"
checkpoint.ROWS_FILE = checkpoint.CKPT_DIR / "rows.jsonl"

import db  # noqa: E402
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


class CrashDuringFetch(RuntimeError):
    """模拟进程在第 N 个组合处被杀：异常穿透 run_once，收尾的整轮入库不会执行。"""


def make_rows(breed: str, n: int) -> list[dict]:
    """造 n 条可入库的假报价。

    place 必须逐条不同：快照表唯一键是 (category, trade_date, product, place)，
    产地重复的行会被 upsert 合并成一行——那是幂等设计该有的行为，
    但会让"库里几条"这种断言失去意义（第一版就在这里连错三个断言）。
    """
    counties = ["沂南县", "莒南县", "临沭县", "郯城县", "费县"]
    return [{
        "trade_date": "2026-12-18", "product": breed,
        "place": f"山东临沂市{counties[i % len(counties)]}",
        "price_raw": f"{6.0 + i * 0.5:.2f}元/公斤",
        "page": 1, "category": "苹果",
        "breed_filter": breed, "province_filter": "全国",
    } for i in range(n)]


def db_breeds() -> list[tuple[str, int]]:
    con = sqlite3.connect(_tmp / "test.db")
    try:
        return con.execute(
            "SELECT breed_filter, COUNT(*) FROM market_quote GROUP BY 1 ORDER BY 1"
        ).fetchall()
    finally:
        con.close()


COMBOS = [{"category": "苹果", "breed": b, "breed_id": i, "prov": "全国", "prov_id": 0}
          for i, b in enumerate(["A号", "B号", "C号", "D号"])]

# ---------------------------------------------------------------
print("=" * 60)
print("增量入库：崩溃发生在采集第 3 个组合时")
print("=" * 60)

import fetcher  # noqa: E402

seen: list[str] = []


def fake_crawl(cat_name, cat_id, breed, breed_id, prov, prov_id,
               max_pages=5, start_page=1, already_got=0):
    seen.append(breed)
    if breed == "C号":
        raise CrashDuringFetch("模拟断电")
    return {"rows": make_rows(breed, 3), "declared_total": 3,
            "stop_reason": "reached_total", "pages": 1}


fetcher.crawl = fake_crawl

try:
    main.run_once(combos=COMBOS, max_pages=1, budget=9, cooldown=0)
    crashed = False
except CrashDuringFetch:
    crashed = True

check("测试前提成立：崩溃确实发生在第 3 个组合", crashed and seen == ["A号", "B号", "C号"])
rows_in_db = db_breeds()
check("前两个已完成组合的数据已在库里（这就是增量入库的意义）",
      rows_in_db == [("A号", 3), ("B号", 3)],
      f"实际 {rows_in_db}；旧实现这里会是空表——整轮入库在崩溃点之后，永远到不了")
check("崩溃点当批的行不入库是正确行为（未走完组合流程，行还在断点里）",
      ("C号", 3) not in rows_in_db)
check("历史表同样被增量写入（走势图依赖它）",
      sqlite3.connect(_tmp / "test.db").execute(
          "SELECT COUNT(*) FROM market_quote_history").fetchone()[0] == 6)

# ---------------------------------------------------------------
print("\n续跑：重启后从断点接着采，A/B 不重抓、崩溃漏下的行补齐")
# ---------------------------------------------------------------
seen.clear()


def fake_crawl2(cat_name, cat_id, breed, breed_id, prov, prov_id,
                max_pages=5, start_page=1, already_got=0):
    seen.append(breed)
    return {"rows": make_rows(breed, 3), "declared_total": 3,
            "stop_reason": "reached_total", "pages": 1}


fetcher.crawl = fake_crawl2
main.run_once(combos=COMBOS, max_pages=1, budget=9, cooldown=0)

check("已完成组合没有被重抓（省配额是断点的第一目的）",
      "A号" not in seen and "B号" not in seen, f"实际重抓了 {seen}")
check("C/D 在续跑中被采到", "C号" in seen and "D号" in seen)
check("四个组合最终都在库里且每个 3 行、无重复",
      db_breeds() == [("A号", 3), ("B号", 3), ("C号", 3), ("D号", 3)],
      f"实际 {db_breeds()}")
check("续跑后断点已清除（入库成功即使命结束）",
      not checkpoint.STATE_FILE.exists() and not checkpoint.ROWS_FILE.exists())

print("\n" + "=" * 60)
print(f"===== {PASS} 通过 / {FAIL} 失败 =====")
print("=" * 60)
sys.exit(0 if FAIL == 0 else 1)

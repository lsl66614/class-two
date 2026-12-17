"""
[INPUT]: 依赖同目录 src/checkpoint 的 RunCheckpoint/combo_key；依赖临时目录隔离，不碰 data/.checkpoint
[OUTPUT]: 纯 assert 脚本。直接运行：python tests/test_checkpoint.py
[POS]: topic2_market 断点层的回归测试。核心用例是"进程被杀后重跑不重抓"与"跨日不复用断点"，
       这两条是断点存在与否的唯一区别——没有它们，断点只是多写了一个文件
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config  # noqa: E402
import checkpoint  # noqa: E402

# 隔离：断点目录指到临时目录，绝不碰 data/.checkpoint 里的真实进度
_tmp = Path(tempfile.mkdtemp())
checkpoint.CKPT_DIR = _tmp / ".checkpoint"
checkpoint.STATE_FILE = checkpoint.CKPT_DIR / "state.json"
checkpoint.ROWS_FILE = checkpoint.CKPT_DIR / "rows.jsonl"

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def fresh_day(day: str) -> None:
    """清空断点目录，模拟一次全新启动。"""
    for p in (checkpoint.STATE_FILE, checkpoint.ROWS_FILE):
        try:
            p.unlink()
        except FileNotFoundError:
            pass


print("=" * 60)
print("断点层测试")
print("=" * 60)

# ---------------------------------------------------------------
print("\n[1] combo_key 稳定性")
# ---------------------------------------------------------------
c1 = {"category": "苹果", "breed": "红富士", "prov": "山东"}
c2 = {"category": "苹果", "breed": "红富士", "prov": "山东", "breed_id": 1035, "prov_id": 15}
check("同组合不同附加字段得到同一 key",
      checkpoint.combo_key(c1) == checkpoint.combo_key(c2))
check("key 含品类，避免跨品类撞车",
      checkpoint.combo_key({"category": "土豆", "breed": "红富士", "prov": "山东"})
      != checkpoint.combo_key(c1),
      "土豆与苹果的同名品种必须区分开")

# ---------------------------------------------------------------
print("\n[2] 断点落盘与恢复")
# ---------------------------------------------------------------
fresh_day("2026-12-17")
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-17")
check("新断点初始为空", not ck.done and not ck.rows)

ck.append_rows([{"breed": "红富士", "price": 6.0},
                {"breed": "嘎啦", "price": 5.0}])
ck.mark_done(checkpoint.combo_key(c1), {"breed": "红富士", "prov": "山东", "got": 2})
check("append_rows 后内存有行", len(ck.rows) == 2)
check("rows.jsonl 已落盘", checkpoint.ROWS_FILE.exists())
check("落盘行数正确",
      len(checkpoint.ROWS_FILE.read_text(encoding="utf-8").strip().splitlines()) == 2)

# 模拟进程重启
ck2 = checkpoint.RunCheckpoint.load_or_new("2026-12-17")
check("重启后读回已落盘的行", len(ck2.rows) == 2)
check("重启后已完成组合仍在", ck2.is_done(checkpoint.combo_key(c1)))
check("重启后跳过已完成组合的依据正确", ck2.is_done("苹果|红富士|山东"))
check("未完成的组合不被误判为完成", not ck2.is_done("苹果|嘎啦|山东"))

# ---------------------------------------------------------------
print("\n[3] 续抓页码")
# ---------------------------------------------------------------
fresh_day("2026-12-17")
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-17")
k = checkpoint.combo_key(c1)
check("未记录断点时从第 1 页开始", ck.start_page(k) == 1)
ck.mark_resume(k, 3)
check("记录断点后从第 3 页开始", ck.start_page(k) == 3)
ck2 = checkpoint.RunCheckpoint.load_or_new("2026-12-17")
check("重启后续抓页码保持", ck2.start_page(k) == 3)
ck2.mark_done(k, {"breed": "红富士", "prov": "山东"})
check("标记完成后清掉续抓断点", ck2.start_page(k) == 1)

# ---------------------------------------------------------------
print("\n[4] 跨日不复用")
# ---------------------------------------------------------------
fresh_day("2026-12-17")
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-17")
ck.append_rows([{"breed": "红富士", "price": 6.0}])
ck.mark_done(checkpoint.combo_key(c1), {"breed": "红富士", "prov": "山东"})

ck_next = checkpoint.RunCheckpoint.load_or_new("2026-12-18")
check("换采集日后断点清空", not ck_next.done and not ck_next.rows,
      "隔天行情已变，续抓昨日剩余组合会把两个时点混进同一轮")
check("换日后 day 字段更新", ck_next.day == "2026-12-18")

# ---------------------------------------------------------------
print("\n[5] 损坏断点的容错")
# ---------------------------------------------------------------
fresh_day("2026-12-17")
checkpoint.CKPT_DIR.mkdir(parents=True, exist_ok=True)
checkpoint.STATE_FILE.write_text("{ 这不是合法 JSON", encoding="utf-8")
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-17")
check("state.json 损坏时开新断点而不崩", not ck.done)

fresh_day("2026-12-17")
checkpoint.CKPT_DIR.mkdir(parents=True, exist_ok=True)
# 真实崩溃场景：state.json 已正常落盘，rows.jsonl 的最后一行被截断
checkpoint.STATE_FILE.write_text(json.dumps({
    "day": "2026-12-17", "round": 2, "done": {}, "resume": {},
}, ensure_ascii=False), encoding="utf-8")
checkpoint.ROWS_FILE.write_text(
    json.dumps({"breed": "红富士"}, ensure_ascii=False) + "\n"
    + '{"breed": "半截行"',      # 断电时最后一行可能是半截
    encoding="utf-8")
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-17")
check("半截行被跳过、其余行保留", len(ck.rows) == 1,
      f"实际 {len(ck.rows)} 行")
check("损坏的 rows 不影响 state 恢复", ck.round_no == 2)

# ---------------------------------------------------------------
print("\n[6] purge 清干净")
# ---------------------------------------------------------------
fresh_day("2026-12-17")
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-17")
ck.append_rows([{"breed": "红富士", "price": 6.0}])
ck.mark_done(checkpoint.combo_key(c1), {"breed": "红富士", "prov": "山东"})
ck.purge()
check("purge 后内存清空", not ck.done and not ck.rows)
check("purge 后文件删除",
      not checkpoint.STATE_FILE.exists() and not checkpoint.ROWS_FILE.exists())
ck3 = checkpoint.RunCheckpoint.load_or_new("2026-12-17")
check("purge 后重启是全新断点", not ck3.done and not ck3.rows)

# ---------------------------------------------------------------
print("\n[7] 轮次计数持久化")
# ---------------------------------------------------------------
fresh_day("2026-12-17")
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-17")
check("新断点从第 1 轮开始", ck.round_no == 1)
ck.bump_round()
ck.bump_round()
check("两次 bump 后为第 3 轮", ck.round_no == 3)
ck2 = checkpoint.RunCheckpoint.load_or_new("2026-12-17")
check("重启后轮次保持", ck2.round_no == 3,
      "轮次丢了会让 result.json 的采集口径少算")

print("\n" + "=" * 60)
print(f"===== {PASS} 通过 / {FAIL} 失败 =====")
print("=" * 60)
sys.exit(0 if FAIL == 0 else 1)

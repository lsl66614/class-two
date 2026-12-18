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

# ---------------------------------------------------------------
print("\n[8] 增量入库游标 commit()")
# ---------------------------------------------------------------
fresh_day("2026-12-18")
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-18")
committed: list[list[dict]] = []


def ingest(batch):
    committed.append(list(batch))
    return len(batch)


check("没有行时 commit 返回 0 且不调用 ingest", ck.commit(ingest) == 0 and not committed)

ck.append_rows([{"r": 1}, {"r": 2}])
check("commit 提交全部待提交行", ck.commit(ingest) == 2)
check("游标推进到行尾", ck.flushed == 2 and not ck.pending_rows())
check("再次 commit 不重复提交", ck.commit(ingest) == 0 and len(committed) == 1)

ck.append_rows([{"r": 3}])
check("新追加的行成为待提交尾巴", ck.pending_rows() == [{"r": 3}])
ck.commit(ingest)
check("第二批只提交增量、不重提旧行", committed[1] == [{"r": 3}])
check("两批合计覆盖全部行且不重复",
      [x["r"] for b in committed for x in b] == [1, 2, 3])

# ---------------------------------------------------------------
print("\n[9] commit 跨进程重启保持")
# ---------------------------------------------------------------
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-18")
check("重启后游标已恢复", ck.flushed == 3, f"实际 {ck.flushed}")
check("重启后没有待提交行", not ck.pending_rows())
ck.append_rows([{"r": 4}])
ck2 = checkpoint.RunCheckpoint.load_or_new("2026-12-18")
check("重启后仍能识别未提交的那一行", ck2.pending_rows() == [{"r": 4}],
      "已落盘但没入库的行必须被下一进程补提交，否则增量入库等于没做")

# ---------------------------------------------------------------
print("\n[10] ingest 抛异常时游标不动")
# ---------------------------------------------------------------
fresh_day("2026-12-18")
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-18")
ck.append_rows([{"r": 1}, {"r": 2}])


def boom(batch):
    raise RuntimeError("数据库被占住")


try:
    ck.commit(boom)
except RuntimeError:
    pass
check("入库失败时游标原地不动", ck.flushed == 0)
check("入库失败时行仍待提交", len(ck.pending_rows()) == 2)
check("失败后游标未写进 state.json",
      json.loads(checkpoint.STATE_FILE.read_text(encoding="utf-8"))["flushed"] == 0)
ck.commit(ingest)
check("下一次提交把上次失败的行一并带走",
      [x["r"] for x in committed[-1]] == [1, 2],
      "宁可重提（upsert 幂等）也不许漏行")

# ---------------------------------------------------------------
print("\n[11] 状态与行文件不同步时夹游标")
# ---------------------------------------------------------------
fresh_day("2026-12-18")
checkpoint.CKPT_DIR.mkdir(parents=True, exist_ok=True)
checkpoint.STATE_FILE.write_text(json.dumps({
    "day": "2026-12-18", "round": 1, "done": {}, "resume": {}, "flushed": 99,
}, ensure_ascii=False), encoding="utf-8")
checkpoint.ROWS_FILE.write_text(
    json.dumps({"r": 1}, ensure_ascii=False) + "\n", encoding="utf-8")
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-18")
check("游标大于行数时被夹回合法区间", ck.flushed == 1, f"实际 {ck.flushed}")
check("夹回后没有行被漏掉", len(ck.pending_rows()) == 0 and len(ck.rows) == 1)

# ---------------------------------------------------------------
print("\n[12] purge 同时清掉游标")
# ---------------------------------------------------------------
fresh_day("2026-12-18")
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-18")
ck.append_rows([{"r": 1}, {"r": 2}])
ck.commit(ingest)
ck.purge()
check("purge 后游标归零", ck.flushed == 0)
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-18")
check("purge 后重启游标也是零", ck.flushed == 0,
      "游标不清零会让下一轮从错误的偏移开始、漏提交整批行")

# ---------------------------------------------------------------
print("\n[13] state.json 原子写（中途失败不毁旧文件）")
# ---------------------------------------------------------------
# write_text 是截断重写：写到一半被杀 → state.json 半截 → load_or_new 当损坏断点
# 并 purge()，连 rows.jsonl 一起删。改成 .tmp + os.replace 后，旧文件要么完整保留、
# 要么被完整替换。
fresh_day("2026-12-17")
ck = checkpoint.RunCheckpoint.load_or_new("2026-12-17")
ck.append_rows([{"r": 1}, {"r": 2}])
ck.mark_resume(checkpoint.combo_key(c1), 2)
tmp_name = checkpoint.STATE_FILE.name + ".tmp"
check("成功写入后不残留 .tmp 文件",
      not checkpoint.STATE_FILE.with_name(tmp_name).exists())
good = checkpoint.STATE_FILE.read_text(encoding="utf-8")

_orig_replace = checkpoint.os.replace


def _boom_replace(src, dst):
    raise OSError("模拟断电：替换前失败")


checkpoint.os.replace = _boom_replace
raised = False
try:
    try:
        ck.mark_done(checkpoint.combo_key(c1), {"breed": "红富士", "prov": "山东"})
    except OSError:
        raised = True
finally:
    checkpoint.os.replace = _orig_replace

check("写 state 中途失败会抛出（不静默吞）", raised)
check("旧 state.json 仍是完整可读的旧内容",
      json.loads(checkpoint.STATE_FILE.read_text(encoding="utf-8")) == json.loads(good))
ck_after = checkpoint.RunCheckpoint.load_or_new("2026-12-17")
check("失败后重启：已落盘行还在、没被当成损坏断点 purge 掉",
      len(ck_after.rows) == 2,
      f"得到 {len(ck_after.rows)} 行")

print("\n" + "=" * 60)
print(f"===== {PASS} 通过 / {FAIL} 失败 =====")
print("=" * 60)
sys.exit(0 if FAIL == 0 else 1)

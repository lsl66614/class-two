"""
[INPUT]: 依赖 config.DATA_DIR 定位断点目录；依赖 json / pathlib 做读写
[OUTPUT]: 导出 RunCheckpoint 类与 combo_key()，提供「已完成的组合 + 已抓到的行」落盘与恢复；
          state.json 原子写（先写 state.json.tmp 再 os.replace），写盘中断不留半截状态；
          resume 条目为 {"page": 起始页, ...meta}（mark_resume 可带 got/declared/pages，
          resume_meta 读回），兼容旧版纯 int 的 resume 值
[POS]: topic2_market 的断点层。一轮采集跨 47-70 分钟、中途必然被 503 打断，
       而 main.run_once 的 all_rows 是局部变量、只在采集全部结束后才入库——
       进程一退出，已抓到的几百条全丢，重启从第 1 个组合重来。
       本层把进度落盘，下次启动跳过已完成部分继续。
       按采集日分区（state.json 里的 day 字段）：跨日重跑不复用昨日断点，
       因为隔天行情已变，续抓昨日剩余组合会把两个时点的报价混进同一轮。
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import json
import os
from pathlib import Path

import config

# 断点目录。放在 data/ 下而不是 runs/：它是可重跑的中间状态，
# 与 data/market.db 同属「采集过程」的产物，清理 data/ 时一起清掉才合理。
CKPT_DIR = config.DATA_DIR / ".checkpoint"
STATE_FILE = CKPT_DIR / "state.json"
ROWS_FILE = CKPT_DIR / "rows.jsonl"


def combo_key(c: dict) -> str:
    """组合的稳定标识。

    用「品类|品种|省份」而不是列表下标：命令行换 --provinces 或 --breeds 时
    组合数与顺序都会变，下标会错位，续抓就跳到别的组合上。
    """
    return f"{c['category']}|{c['breed']}|{c['prov']}"


class RunCheckpoint:
    """一轮采集的断点。

    用法：
        ck = RunCheckpoint.load_or_new("2026-12-17")
        for c in combos:
            if ck.is_done(combo_key(c)):
                continue                      # 跳过已完成，不花配额
            rows = fetch(...)
            ck.append_rows(rows)              # 立刻落盘，进程死了也不丢
            ck.mark_done(combo_key(c), meta)  # 记完成状态
        ck.purge()                            # 整轮成功后才清
    """

    def __init__(self, day: str, done: dict | None = None,
                 resume: dict | None = None, round_no: int = 1,
                 flushed: int = 0):
        self.day = day
        # key → {category, breed, prov, got, declared, pages, stop_reason}
        self.done: dict[str, dict] = done or {}
        # key → {"page": 下次从第几页开始, "got"/"declared"/"pages": 已累计进度}
        # 只对被打断、尚未完成的组合有效。旧断点的值可能只是 int 页码（兼容）。
        self.resume: dict[str, dict | int] = resume or {}
        self.round_no = round_no
        # rows 里**已提交入库**的前缀长度（增量入库游标）。
        # 用下标前缀而不是「已提交组合集合」：同一 (品种,省份) 组合被打断后
        # 续抓，其行分多次 append，集合口径会把半截组合整批跳过或整批重提。
        # 前缀口径只关心"哪几行还没提交过"，天然幂等。
        self.flushed = max(0, int(flushed))
        self._rows: list[dict] = []
        self._rows_fh = None

    # ---------------- 载入与保存 ----------------

    @classmethod
    def load_or_new(cls, day: str) -> "RunCheckpoint":
        """同一天有断点就续，否则开新的。

        day 是采集日（YYYY-MM-DD），不是时间戳。用时间戳的话每次启动都是新断点，
        等于没有断点。
        """
        CKPT_DIR.mkdir(parents=True, exist_ok=True)
        if STATE_FILE.exists():
            try:
                st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                st = None
            if st and st.get("day") == day:
                ck = cls(day, st.get("done") or {}, st.get("resume") or {},
                         int(st.get("round") or 1), int(st.get("flushed") or 0))
                ck._load_rows()
                # 上次崩溃时可能先写了 rows.jsonl、还没推进 flushed（或反之）。
                # 游标比行数大只能说明状态与行文件不同步，夹到合法区间，
                # 宁可重提一次（upsert 幂等）也不许漏掉任何一行。
                ck.flushed = min(ck.flushed, len(ck._rows))
                return ck
            # 跨日的旧断点没有复用价值，直接清掉，避免 rows.jsonl 越积越大
            cls(day).purge()

        # 新断点：确保 rows.jsonl 是空的，否则会混进上一轮残留
        ROWS_FILE.write_text("", encoding="utf-8")
        return cls(day)

    def _load_rows(self) -> None:
        if not ROWS_FILE.exists():
            return
        for line in ROWS_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                self._rows.append(json.loads(line))
            except json.JSONDecodeError:
                # 断电时最后一行可能是半截，跳过它而不是整轮作废
                continue

    def _save_state(self) -> None:
        """原子写 state.json：先写 .tmp 再 os.replace。

        write_text 是「截断 + 重写」：写到一半进程被杀，state.json 只剩半截 →
        下次 load_or_new 判成损坏断点并 purge()，把 rows.jsonl 里已抓的行一起删掉。
        同目录 os.replace 是原子的：要么旧内容，要么新内容，没有半截。
        """
        CKPT_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_name(STATE_FILE.name + ".tmp")
        tmp.write_text(json.dumps({
            "day": self.day,
            "round": self.round_no,
            "done": self.done,
            "resume": self.resume,
            "flushed": self.flushed,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, STATE_FILE)

    # ---------------- 进度 ----------------

    def is_done(self, key: str) -> bool:
        return key in self.done

    def start_page(self, key: str) -> int:
        """该组合下次应从第几页开始。没有断点就从第 1 页。

        resume 的值是 {page, got, declared, pages}；兼容旧断点（只存页码的 int）。
        """
        r = self.resume.get(key, 1)
        if isinstance(r, dict):
            return int(r.get("page", 1))
        return int(r)

    def resume_meta(self, key: str) -> dict:
        """该组合被打断前已累计的进度（got/declared/pages）。旧断点只存页码 → 返回 {}。"""
        r = self.resume.get(key)
        return dict(r) if isinstance(r, dict) else {}

    def mark_done(self, key: str, meta: dict) -> None:
        """标记组合完成，并清掉它的续抓断点。"""
        self.done[key] = meta
        self.resume.pop(key, None)
        self._save_state()

    def mark_resume(self, key: str, page: int, meta: dict | None = None) -> None:
        """记录被打断的组合应从哪页续抓，以及已累计的 got/declared/pages。

        只存页码不够：进程重启后 combo_report 是从 ck.done 重建的，半截组合
        不在里面——没有这些数字，续抓后这个组合的 got 只算重启后的部分。
        """
        entry = {"page": max(1, int(page))}
        if meta:
            entry.update(meta)
        self.resume[key] = entry
        self._save_state()

    def bump_round(self) -> int:
        self.round_no += 1
        self._save_state()
        return self.round_no

    # ---------------- 数据 ----------------

    def append_rows(self, rows: list[dict]) -> None:
        """立刻把这一批行追加落盘并 flush。

        为什么要 flush：进程被 Ctrl-C 或断电时，缓冲区里的内容不会写盘。
        每批几十行，flush 的开销可以忽略，丢数据的代价是几十分钟配额。

        为什么先写 state：rows.jsonl 若存在而 state.json 不存在，
        重启时会被判定成"全新断点"并把 rows.jsonl 清空——已抓的行全丢。
        保证任何一次落盘之前 state 已在盘上，这个窗口就不存在。
        """
        if not rows:
            return
        CKPT_DIR.mkdir(parents=True, exist_ok=True)
        if not STATE_FILE.exists():
            self._save_state()
        with ROWS_FILE.open("a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
            f.flush()
        self._rows.extend(rows)

    @property
    def rows(self) -> list[dict]:
        return self._rows

    def pending_rows(self) -> list[dict]:
        """还没提交入库的那段行（游标之后的尾巴）。"""
        return self._rows[self.flushed:]

    def commit(self, ingest) -> int:
        """把游标之后的行交给 `ingest(df)` 入库，成功才推进游标。

        为什么需要它：`run_once` 原本在整轮采集结束后才 `upsert_quotes`，
        一轮 79 组合实测 1 小时 43 分（12-18，[1/79]→[79/79]），
        中途被杀虽然 `rows.jsonl` 保住了行，库里没有——
        必须重启续跑到完才落库。边采边提交把「已抓但没入库」的窗口
        从整轮缩到单个组合。

        游标在 `ingest` 返回后才前进：入库抛异常时游标不动，
        下一次调用连同这批一起重提。`upsert_quotes` 按唯一键幂等，
        重提不会产生重复行，所以这里宁可重做不可漏做。

        返回本次提交的行数；没有待提交行时返回 0，不调用 ingest。
        """
        pend = self.pending_rows()
        if not pend:
            return 0
        n = ingest(pend)
        self.flushed += len(pend)
        self._save_state()
        return n or 0

    # ---------------- 清理 ----------------

    def purge(self) -> None:
        """删除断点。整轮成功入库后调用，否则下次会跳过已完成的组合。"""
        self.done.clear()
        self.resume.clear()
        self._rows.clear()
        self.flushed = 0
        for p in (STATE_FILE, ROWS_FILE):
            try:
                p.unlink()
            except FileNotFoundError:
                pass

    # ---------------- 报告 ----------------

    def restored_summary(self) -> str:
        """给日志用的一句话：续了几个组合、已有多少行、其中几行已入库。"""
        return (f"续用断点：已完成 {len(self.done)} 个组合、"
                f"待续 {len(self.resume)} 个、已落盘 {len(self._rows)} 行"
                f"（其中 {self.flushed} 行已入库，余 {len(self._rows) - self.flushed} 行待补提交）")

#!/usr/bin/env python3
"""
课题二可移植包 —— 一键自检。

解压本包、装好 requirements.txt 后跑这一条命令，即可确认环境就绪：
    python verify.py

它依次验证四件事（全部不联网、不碰生产数据）：
  1) 9 个测试文件、267 条断言全过（测试内部用临时库，跑完自动清理）
  2) expand_combos 能展开（--dry-run 等价物，打印组合清单）
  3) --offline 出图链路通（空库时走势图跳过属正常状态，不是错误）
  4) 图表离线化真的成功（offline_ready=true，否则 HTML 会白屏）

退出码：全过 = 0；任一步失败 = 1，并打印哪一步没过、怎么修。
"""

import subprocess
import sys
import tempfile
from pathlib import Path

# Windows 控制台默认 GBK：中文本身可编码，但生僻字符（如组合字典 repr 里的
# \u01bb）会抛 UnicodeEncodeError 让自检当场崩。只加 errors="replace"：
# 保留平台编码（中文正常显示），编码不了的字符变 "?" 而不是崩。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, OSError):
        pass

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "topic2_market" / "src"
TESTS = ROOT / "topic2_market" / "tests"

TEST_FILES = [
    "test_clean.py",              # 58
    "test_checkpoint.py",         # 47
    "test_incremental_commit.py", # 8
    "test_stale.py",              # 14
    "test_breed_prov.py",         # 23
    "test_price_trend.py",        # 18
    "test_fetcher_resilience.py", # 37
    "test_breed_dist.py",         # 14
    "test_adversarial.py",        # 48
]
TOTAL_ASSERTS = 267

STEPS = []


def step(name: str) -> None:
    print(f"\n{'=' * 56}\n[{name}]\n{'=' * 56}")
    STEPS.append(name)


def run(cmd: list[str], cwd: Path) -> int:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace").returncode


def main() -> int:
    py = sys.executable
    failures = []

    # ---- 1) 测试 ----
    step(f"测试：{len(TEST_FILES)} 个文件 {TOTAL_ASSERTS} 条断言")
    for t in TEST_FILES:
        rc = run([py, str(TESTS / t)], cwd=ROOT / "topic2_market")
        mark = "PASS" if rc == 0 else "FAIL"
        print(f"  [{mark}] {t}")
        if rc != 0:
            failures.append(f"测试 {t} 未通过（rc={rc}）——先看它的输出，"
                            "通常是依赖版本不对：核对 requirements.txt 的 == 版本")

    # ---- 2) 组合展开（--dry-run 等价物，不联网）----
    step("组合展开：expand_combos（默认 632；全国口径 79）")
    code = (
        "import sys; sys.path.insert(0, r'%s');"
        "import main; combos = main.expand_combos(provinces=['全国']);"
        "print(len(combos)); assert len(combos) == 79, len(combos);"
        "print(combos[0])" % SRC
    )
    r = subprocess.run([py, "-c", code], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode == 0 and "79" in r.stdout:
        print(f"  [PASS] 全国口径展开 79 个组合，首个：{r.stdout.strip().splitlines()[-1]}")
    else:
        failures.append(f"组合展开失败：{r.stderr.strip()[:200]}")

    # ---- 3) 出图链路（--offline，不联网）----
    # 先用几条真实结构的行灌进临时库：空库时 11 张图全是空串、
    # render_offline 不会被触发、assets/echarts.min.js 不会就位，
    # offline_ready 会报 False——那是「没有图可渲染」不是「链路坏了」。
    # 灌数据后出图链路才真正走一遍（渲染 → 离线化 → 判定）。
    step("出图链路：灌样例行 → main.py --offline（不联网；从库读回重出图）")
    env_code = (
        "import sys, tempfile; sys.path.insert(0, r'%s');"
        "import config;"
        "config.DSN = 'sqlite:///' + tempfile.mkdtemp().replace('\\\\', '/') + '/verify.db';"
        "import pandas as pd; import db; import main;"
        "db.init_schema();"
        "df = pd.DataFrame(["
        "  {'category':'苹果','trade_date':'2026-12-18','product':'红富士',"
        "   'place':'山东临沂市沂南县','prov_short':'山东','city':'临沂市',"
        "   'county':'沂南县','price_kg':8.0,'price_raw':'4.0元/斤',"
        "   'price_unit':'元/斤','page':1,'breed_filter':'红富士',"
        "   'province_filter':'全国'},"
        "  {'category':'土豆','trade_date':'2026-12-18','product':'黄心土豆',"
        "   'place':'山东临沂市莒南县','prov_short':'山东','city':'临沂市',"
        "   'county':'莒南县','price_kg':1.0,'price_raw':'0.5元/斤',"
        "   'price_unit':'元/斤','page':1,'breed_filter':'黄心土豆',"
        "   'province_filter':'全国'}"
        "]);"
        "db.upsert_quotes(df, '2026-12-18 00:00:00');"
        "main.run_once(offline=True);"
        "import json; r = json.loads(open(config.OUTPUT_DIR / 'result.json', encoding='utf-8').read());"
        "print('offline_ready =', r['offline_ready']);"
        "print('charts 非空 =', sum(1 for v in r['charts'].values() if v));"
        "assert r['offline_ready'] is True" % SRC
    )
    r = subprocess.run([py, "-c", env_code], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode == 0:
        print(f"  [PASS] {r.stdout.strip()}")
        print("  （空库时走势图为空串属正常：历史表还没有采集日）")
    else:
        failures.append(f"出图链路失败：{r.stderr.strip()[-300:]}")

    # ---- 汇总 ----
    print(f"\n{'=' * 56}")
    if failures:
        print(f"自检未通过（{len(failures)} 项）：")
        for f in failures:
            print(f"  - {f}")
        print("=" * 56)
        return 1
    print(f"自检全部通过：{len(STEPS)} 步 / {TOTAL_ASSERTS} 条断言 / 出图链路通。")
    print("下一步（会真联网采集，按 SKILL.md 的限流纪律）：")
    print(f"  cd topic2_market/src && {py} main.py --provinces 全国")
    print("=" * 56)
    return 0


if __name__ == "__main__":
    sys.exit(main())

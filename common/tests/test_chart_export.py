"""
[INPUT]: 依赖 common/chart_export.py 与 pyecharts；写临时目录，不碰任何课题的 output/
[OUTPUT]: 纯 assert 脚本，打印 N 通过 / N 失败，失败时 exit 1。
          直接运行：python common/tests/test_chart_export.py
[POS]: common/chart_export 的回归测试（2026-12-19 补）。
       此前 common 只有调度装配有测试，图表输出层没有——而它是三课题共用的，
       改坏了是三个课题一起坏，且离线化失效是静默的（HTML 仍写本地路径，打开白屏）。
       本轮新增的「标签页标题」行为一并锁住：交付时一个目录十几张图，
       标签页全叫 Awesome-pyecharts 就认不出谁是谁。
[PROTOCOL]: 更新本头后同步检查 ../CLAUDE.md
"""

import re
import sys
import tempfile
from pathlib import Path

_COMMON = Path(__file__).resolve().parent.parent          # common/
_ROOT = _COMMON.parent                                    # 项目根 = common/ 的上一级
sys.path.insert(0, str(_COMMON))             # 让 `import chart_export` 成立

from pyecharts import options as opts         # noqa: E402
from pyecharts.charts import Bar, Line        # noqa: E402

import chart_export as ce                     # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def bar(title=None, subtitle=None, page_title=None):
    init = opts.InitOpts(width="10px")
    if page_title:
        init = opts.InitOpts(width="10px", page_title=page_title)
    c = Bar(init_opts=init).add_xaxis(["河南", "山东"]).add_yaxis("均价", [1.1, 1.3])
    if title is not None or subtitle is not None:
        # 构造参数叫 subtitle，落进 options 后键名是 subtext——两处名字不一致，
        # 实现读的是后者，测试传的是前者
        c.set_global_opts(title_opts=opts.TitleOpts(title=title, subtitle=subtitle))
    return c


def title_of(path) -> str:
    m = _TITLE_RE.search(Path(path).read_text(encoding="utf-8"))
    return m.group(1).strip() if m else ""


_TITLE_RE = re.compile(r"<title>(.*?)</title>", re.S)
_tmp = Path(tempfile.mkdtemp())

# ---------------------------------------------------------------
print("=" * 62)
print("[1] chart_page_title：从 title 组件取名")
print("=" * 62)

check("只有主标题", ce.chart_page_title(bar(title="各省均价")) == "各省均价")
check("有副标题时只取主标题（subtext 是图内口径说明，拼进标签页会截成半句话）",
      ce.chart_page_title(bar(title="同品种跨省均价", subtitle="品种固定不变，只比产地；每省样本≥5 条"))
      == "同品种跨省均价",
      f"实际 {ce.chart_page_title(bar(title='同品种跨省均价', subtitle='品种固定不变，只比产地；每省样本≥5 条'))!r}")
check("只有副标题 → 视为无标题，退回 fallback",
      ce.chart_page_title(bar(subtitle="土豆"), fallback="stem") == "stem")
check("无 title 组件 → 用 fallback",
      ce.chart_page_title(Bar(), fallback="price_trend") == "price_trend")
check("无 title 组件且无 fallback → None",
      ce.chart_page_title(Bar()) is None)
check("空白归一（换行/多空格压成单空格）",
      ce.chart_page_title(bar(title="各省\n  均价")) == "各省 均价",
      f"实际 {ce.chart_page_title(bar(title='各省\n  均价'))!r}")
check("纯空白标题当没有，退回 fallback",
      ce.chart_page_title(bar(title="   "), fallback="stem") == "stem")
check("< > & 转义，不破坏 <title> 标签结构",
      ce.chart_page_title(bar(title="a<b & c>")) == "a&lt;b &amp; c&gt;",
      f"实际 {ce.chart_page_title(bar(title='a<b & c>'))!r}")
check("超长标题截到 40 字符",
      len(ce.chart_page_title(bar(title="甲" * 60))) == 40)
# 关键取值路径：options["title"] 是 TitleOpts 对象，其 .opts 是 list[dict]
_b = bar(title="对象形态探测")
_raw = _b.options.get("title")
check("options['title'] 是 TitleOpts 对象而非 dict（必须摸 .opts）",
      not isinstance(_raw, dict) and hasattr(_raw, "opts"))
check(".opts 是 list[dict]，取第一项",
      isinstance(_raw.opts, list) and isinstance(_raw.opts[0], dict))

# ---------------------------------------------------------------
print("\n[2] render_offline：标签页标题")
print("=" * 62)

p = ce.render_offline(bar(title="同品种跨省均价", subtitle="苹果 / 红富士"), _tmp, "a1.html")
check("默认 Awesome-pyecharts 被换成图的主标题",
      title_of(p) == "同品种跨省均价", f"实际 {title_of(p)!r}")

p2 = ce.render_offline(Line().add_xaxis(["a"]).add_yaxis("y", [1]), _tmp, "price_trend.html")
check("无 title 组件的图 → 用文件名去后缀当标签页名",
      title_of(p2) == "price_trend", f"实际 {title_of(p2)!r}")

p3 = ce.render_offline(bar(title="图内标题", page_title="我显式设过"), _tmp, "a3.html")
check("调用方显式传过 page_title → 不覆盖",
      title_of(p3) == "我显式设过", f"实际 {title_of(p3)!r}")

# 同一个文件名重渲染两次：chart.render 每次都重写整个 HTML（标签页回到默认值），
# _fix_page_title 每次都重新换上当前图的标题，不会留下上一次的残留
ce.render_offline(bar(title="第一次的标题"), _tmp, "a1.html")
check("重渲染后标签页是最新一次图的标题，不留残留",
      title_of(_tmp / "a1.html") == "第一次的标题",
      f"实际 {title_of(_tmp / 'a1.html')!r}")
ce.render_offline(bar(title="第二次的标题"), _tmp, "a1.html")
check("再次重渲染同样正确",
      title_of(_tmp / "a1.html") == "第二次的标题",
      f"实际 {title_of(_tmp / 'a1.html')!r}")

# ---------------------------------------------------------------
print("\n[3] render_offline：离线化行为（回归，勿改坏）")
print("=" * 62)

html = Path(p).read_text(encoding="utf-8")
check("CDN 引用换成本地 assets/echarts.min.js",
      "assets/echarts.min.js" in html and "assets.pyecharts.org" not in html)
check("echarts.min.js 真就位", (_tmp / "assets" / "echarts.min.js").exists())
st = ce.offline_status(_tmp)
check("offline_ready=True", st["offline_ready"] is True, f"实际 {st}")
check("cdn_dependent 为空", st["cdn_dependent"] == [])

# 模拟本机没有 echarts 源文件。用「路径都不存在」而不是「列表清空」：
# 清空列表会让 _warn_missing 取 [0] 时抛 IndexError，那是测试造的假场景——
# 生产里这张表是固定的模块常量，永远不会是空的
_saved = ce._ECHARTS_CANDIDATES
_tmp2 = Path(tempfile.mkdtemp())
try:
    ce._ECHARTS_CANDIDATES = [_tmp2 / "没有这个文件.js",
                              _tmp2 / "sub" / "也没有.js"]
    check("候选全不存在时 find_echarts_source 返回 None",
          ce.find_echarts_source() is None)
    p4 = ce.render_offline(bar(title="离线化失败时的标题"), _tmp2, "b1.html")
    h4 = Path(p4).read_text(encoding="utf-8")
    check("离线化失败时仍保留 CDN 写法（否则 offline_status 报不出原因）",
          "assets.pyecharts.org" in h4)
    check("离线化失败时标签页标题照样改对（这件事与离线化无关）",
          title_of(p4) == "离线化失败时的标题", f"实际 {title_of(p4)!r}")
    check("offline_status 能报出该 HTML 仍依赖 CDN",
          ce.offline_status(_tmp2)["cdn_dependent"] == ["b1.html"]
          and ce.offline_status(_tmp2)["offline_ready"] is False)
finally:
    ce._ECHARTS_CANDIDATES = _saved

# ---------------------------------------------------------------
print("\n[4] portable：只在写 JSON 时折路径")
print("=" * 62)

check("项目内文件折成相对项目根",
      ce.portable(_ROOT / "topic2_market" / "output" / "prov_bar.html")
      == "topic2_market/output/prov_bar.html")
check("项目外文件原样返回绝对路径",
      str(_tmp / "a1.html") in ce.portable(_tmp / "a1.html"))

print(f"\n===== {PASS} 通过 / {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)

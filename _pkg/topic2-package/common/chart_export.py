"""
[INPUT]: 依赖 pathlib 与 shutil 操作文件；正则替换 HTML 里的 CDN 引用；依赖标准库 logging
[OUTPUT]: 导出 render_offline(chart, out_dir, name)、chart_page_title(chart, fallback)、
          ensure_local_echarts(out_dir)、find_echarts_source()、offline_status(out_dir)、
          portable(path)。render_offline 除本地化 echarts 引用外，还把浏览器标签页标题
          从 pyecharts 默认值换成图自己的 title 组件文字。
          前四个返回真实可用的绝对路径；portable() 专供写进 result.json 时折成相对项目根
[POS]: 三个课题共用的图表输出层。pyecharts 只会写 HTML，离线化这一步是它不管的；
       同时负责把"能不能离线开"这个事实报给 main.py，写进 result.json。
       标签页标题同理：pyecharts 一律写 Awesome-pyecharts，交付时十张图分不清谁是谁。
       告警走 logging，由各课题的 logger 决定落到哪个文件
[PROTOCOL]: 更新本头后同步检查 ../CLAUDE.md
"""

import logging
import re
import shutil
from pathlib import Path

log = logging.getLogger(__name__)

# pyecharts 生成的 HTML 固定引用这个 CDN
_ECHARTS_CDN = re.compile(r'https://assets\.pyecharts\.org/assets/v\d+/echarts\.min\.js')

# pyecharts 不写 page_title 时的浏览器标签页标题。
# 交付时一个 output 目录有十来张图，标签页全叫这个名字就认不出谁是谁，
# 答辩开着排排标签页只能挨个点。render_offline 顺手把它换成图自己的标题。
_DEFAULT_PAGE_TITLE = "Awesome-pyecharts"
_PAGE_TITLE_RE = re.compile(r"(<title>)(.*?)(</title>)", re.S)

# 项目根（common/ 的上一级）。候选路径先按项目内找，再退回开发机残留路径。
_PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 找 echarts.min.js 的顺序。按顺序找，第一个够大的就用。
# 为什么不打包进仓库：1.1 MB 的第三方产物，且 pyecharts 版本升级时要跟着换，放进版本库是负担。
# 为什么先找项目内：原先只列了三个 D:\ 绝对路径，换机器全部失效，
# 而失效是静默的——HTML 仍写 assets/echarts.min.js，打开却是白屏。现在换成可移植的查找顺序：
_ECHARTS_CANDIDATES = [
    # 1) 项目内共享位置：把 echarts.min.js 放这里，三个课题一起用
    _PROJECT_ROOT / "common" / "assets" / "echarts.min.js",
    _PROJECT_ROOT / "assets" / "echarts.min.js",
    # 2) 任一课题已产出的副本（某课题先跑过，其它课题直接复用，不必重复下载）
    _PROJECT_ROOT / "topic1_weather" / "output" / "assets" / "echarts.min.js",
    _PROJECT_ROOT / "topic2_market" / "output" / "assets" / "echarts.min.js",
    _PROJECT_ROOT / "topic3_jd" / "output" / "assets" / "echarts.min.js",
    # 3) 开发机残留路径。换机器必然不存在，只作最后兜底，不作为依赖。
    Path(r"D:\code\3d-footprint-map\node_modules\echarts\dist\echarts.min.js"),
    Path(r"D:\156\frontend\node_modules\echarts\dist\echarts.min.js"),
    Path(r"D:\code\123\frontend\node_modules\echarts\dist\echarts.min.js"),
]

_MIN_SIZE = 100_000      # 小于这个数说明文件损坏或不完整

# 找不到时的醒目告警。文案固定包含"离线化失败"，便于 grep 日志与报告。
_WARN_MISSING = (
    "[警告] 离线化失败，HTML 将依赖 CDN —— 未找到 echarts.min.js。\n"
    "       修复：把 echarts.min.js 放到 {target}，或放 {shared}，重跑即可。\n"
    "       影响：本机有网时图能看；拷到无网机器上会白屏。"
)


def _warn_missing(out_dir: Path) -> None:
    # 文案固定包含"离线化失败"，便于 grep 日志与报告
    log.warning(_WARN_MISSING.format(
        target=Path(out_dir) / "assets" / "echarts.min.js",
        shared=_ECHARTS_CANDIDATES[0],
    ))


def find_echarts_source() -> Path | None:
    """返回第一个可用的 echarts.min.js 源文件路径；一个都没有则返回 None。"""
    for src in _ECHARTS_CANDIDATES:
        if src.exists() and src.stat().st_size > _MIN_SIZE:
            return src
    return None


def ensure_local_echarts(out_dir: Path) -> bool:
    """把 echarts.min.js 就位到 <out_dir>/assets/。已存在则直接返回 True。

    返回 False 表示本机找不到源文件——此时调用方必须把 CDN 依赖这件事
    显式报出去（offline_status），不能静默降级。
    """
    dst = Path(out_dir) / "assets" / "echarts.min.js"
    if dst.exists() and dst.stat().st_size > _MIN_SIZE:
        return True
    src = find_echarts_source()
    if src is None:
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


def offline_status(out_dir: Path) -> dict:
    """报告某课题 output 的离线化就绪情况，供 main.py 写进 result.json。

    offline_ready 的定义是"拷到无网机器双击能开"，两个条件同时成立才算：
      1. assets/echarts.min.js 已就位且完整；
      2. 目录下没有任何 HTML 还在引用 CDN。
    只查第 1 条会漏掉"js 在但 HTML 没替换成功"的半成品状态。
    """
    out_dir = Path(out_dir)
    dst = out_dir / "assets" / "echarts.min.js"
    local_ok = dst.exists() and dst.stat().st_size > _MIN_SIZE
    cdn_htmls = []
    for p in sorted(out_dir.glob("*.html")):
        try:
            if _ECHARTS_CDN.search(p.read_text(encoding="utf-8", errors="ignore")):
                cdn_htmls.append(p.name)
        except OSError:
            cdn_htmls.append(p.name)
    return {
        "offline_ready": bool(local_ok and not cdn_htmls),
        "echarts_local": portable(dst) if local_ok else None,
        "echarts_size": dst.stat().st_size if local_ok else 0,
        "cdn_dependent": cdn_htmls,
    }


def portable(path) -> str:
    """把绝对路径折成「相对项目根」的形式，**仅供写进 result.json 用**。

    为什么必须折：result.json 会随交付包一起发出去。写绝对路径
    （`D:\\crawler-course\\topic1_weather\\output\\temp_trend.html`）时，
    接收方打开看到的是一个只存在于发送方机器上的路径，指向哪里全凭猜测。
    折成 `topic1_weather/output/temp_trend.html` 后，在任何一台机器上
    从项目根出发都能找到它。

    **不要用它代替真实路径去做文件读写**：折出来的相对路径是相对项目根，
    而进程的 cwd 是各课题的 src/，两者不同。读写文件一律用绝对路径，
    只在落 JSON 的那一刻折。

    折不了（文件不在项目根下，例如测试用的临时目录）就原样返回绝对路径——
    那种情况下确实没有更短的真话可说。
    """
    try:
        return Path(path).resolve().relative_to(_PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


def chart_page_title(chart, fallback: str = "") -> str | None:
    """从图表自己的 title 组件里取一个能当浏览器标签页标题的短串。

    取不到就用 fallback（通常是文件名去后缀），都没有则返回 None。
    `chart.options["title"]` 放的是 TitleOpts **对象**而不是 dict（序列化要到渲染时才发生），
    所以要先摸 `.opts`；而 `.opts` 又是 list[dict]，取第一项。
    Grid/Page 这类组合图根本没有 title 组件，走 fallback。
    """
    try:
        raw = chart.options.get("title")
    except AttributeError:
        raw = None
    opts = getattr(raw, "opts", raw)
    if isinstance(opts, list):
        opts = opts[0] if opts else None

    text = ""
    if isinstance(opts, dict):
        # 只取主标题，不拼副标题：subtext 是图内的口径说明（实测长的有 40 字），
        # 拼进标签页会被截成「…覆盖」「…中线」这种半句话，比原名还难认
        text = str(opts.get("text") or "").strip()
    text = re.sub(r"\s+", " ", text).strip() or (fallback or "").strip()
    if not text:
        return None
    # 标题里的 < 会破坏 <title> 标签结构，& 会被当成实体开头
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return text[:40]


def _fix_page_title(path: Path, title: str | None) -> None:
    """把 HTML 里 pyecharts 的默认标签页标题换成图自己的标题。

    只替换默认值与空标题：调用方显式传过 `InitOpts(page_title=...)` 时不动它。
    """
    if not title:
        return

    def repl(m):
        cur = m.group(2).strip()
        if cur and cur != _DEFAULT_PAGE_TITLE:
            return m.group(0)
        return m.group(1) + title + m.group(3)

    html = path.read_text(encoding="utf-8")
    new, n = _PAGE_TITLE_RE.subn(repl, html, count=1)
    if n and new != html:
        path.write_text(new, encoding="utf-8")


def render_offline(chart, out_dir: Path, name: str) -> str:
    """渲染图表到 out_dir/name：本地化 echarts 引用 + 改掉默认标签页标题。

    为什么必须做：课程汇报会在别的机器上演示，报告也要拷给别人。
    只要那台机器没网，pyecharts 默认的输出就是一张白纸——不是图坏了，
    是 echarts.js 没下载下来。本地化之后双击就能开。

    标题这件事与离线化无关，所以放在 ensure 的分支外面：即使本机没有 echarts
    源文件，产出的 HTML 也该有正确的标签页名。

    返回**绝对路径**：调用方拿它读文件、取文件名，两件事都要它真实可用。
    要写进 result.json 时由调用方过一道 `portable()`。
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / name
    chart.render(str(path))

    # 只在 echarts 真就位时才替换 CDN 引用（这是原有行为，说清理由）：
    # 本机没有源文件时保留 CDN 写法，offline_status 才能准确报出
    # 「哪些 HTML 还依赖外网」。改成指向不存在的本地路径同样是白屏，
    # 但报告里就看不出原因了。
    if ensure_local_echarts(out_dir):
        html = path.read_text(encoding="utf-8")
        html = _ECHARTS_CDN.sub("assets/echarts.min.js", html)
        path.write_text(html, encoding="utf-8")
    else:
        # 不再静默返回：图仍然产出（有网能看），但必须让人看见降级了
        _warn_missing(out_dir)

    _fix_page_title(path, chart_page_title(chart, Path(name).stem))
    return str(path)

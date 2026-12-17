"""
[INPUT]: 依赖 config 的登录态 profile、选择器候选与限速参数；通过 playwright-cli 子进程驱动真实 Chrome；
        依赖 tenacity 做重试
[OUTPUT]: 导出 search_keyword(kw, pages) 返回原始 list[dict]；导出 is_logged_in() 判断登录态；
        导出 ensure_session() 保证浏览器会话存在；导出 RiskBlocked 表示被风控拦截；
        导出 load_raw() / save_raw() 落盘与重放原始数据
[POS]: topic3_jd 的采集层。京东搜索页是 React 渲染且强反爬，因此走真实浏览器而非 requests。
       逐页明细走 debug，组合级结论由 main 记 info。
       冷却只标在导航类调用（goto/open）上，本地 eval 不受限——风控数的是搜索请求次数。
       登录判据读 Cookie 而非页面文案；0 命中时区分「风控拦截」与「真的没有商品」
[PROTOCOL]: 更新本头后同步检查 topic3_jd/CLAUDE.md
"""

import json
import logging
import shutil
import subprocess
import time
from pathlib import Path

from tenacity import (retry, retry_if_not_exception_type, stop_after_attempt,
                      wait_exponential)

import config

log = logging.getLogger(__name__)

SESSION = "jd2"

# playwright-cli 在本机是 npm 的 .cmd 包装器，没有 .exe。
# 两处坑都必须绕开，所以这里解析成 [node, js 入口] 而不是裸命令名：
#   1) subprocess.run 不走 shell、不按 PATHEXT 补全扩展名，直接传 "playwright-cli"
#      会抛 FileNotFoundError: [WinError 2]；
#   2) 即便解析到 .cmd，cmd.exe 仍会把 URL 里的 '&' 当成命令分隔符
#      （`...?keyword=x&enc=utf-8&page=1` 被截成三条命令，报 'enc' 不是内部命令）。
# 直接调 node + JS 入口没有 shell 参与，URL 原样传递。
_NODE = shutil.which("node") or "node"
_CLI_JS = Path(shutil.which("playwright-cli") or "").parent / "node_modules" / "@playwright" / "cli" / "playwright-cli.js"
_CLI = [_NODE, str(_CLI_JS)] if _CLI_JS.exists() else [shutil.which("playwright-cli") or "playwright-cli"]

# 登录后才会写入的 Cookie。JSESSIONID 在未登录时也存在，不能当判据；
# unick（昵称）、sdtoken、_pst、thor 才是登录态真正落地的凭据。
_LOGIN_COOKIES = ("unick", "sdtoken", "_pst", "thor")

# 京东风控拦截页的特征文案。拦截页与「搜索结果为空」在 DOM 上一样——
# 都没有 div[data-sku]——但含义相反：前者必须停手等冷却，后者是正常空结果。
_BLOCK_MARKERS = ("访问频繁", "京东验证")

# 距上次 playwright-cli 调用的时刻（time.monotonic）。0 表示本轮还没发过请求。
_last_request_at = 0.0


class PageGone(Exception):
    """浏览器会话已失效（profile 被关掉、进程被杀）。重试没有意义，必须让用户重开。"""


class RiskBlocked(Exception):
    """京东搜索被风控拦截（页面提示「访问频繁」或跳「京东验证」）。

    与「搜索结果为空」在 DOM 上无法区分——两者都没有 div[data-sku]，
    但含义相反：前者必须停手等冷却窗口，后者是正常的空结果。
    """


def _cooldown() -> None:
    """距上次导航不足 PAGE_INTERVAL_SEC 就补足。在重试内部调用，而不是调用前睡一次。

    为什么必须写在重试内部：tenacity 的重试间隔是 1/2/4 秒指数退避，
    若冷却写在重试外层，第一次重试只等 1 秒，比设计的 8 秒还短，
    正好撞进京东的风控窗口——与课题一 weather 踩过的坑是同一个。

    只管导航，不管本地 eval：风控数的是打给 search.jd.com 的请求次数。
    对已加载页面发 eval（滚动、读 DOM、取 Cookie）不产生新的搜索请求，
    若也按 8 秒冷却，单页滚动 7 次就要 56 秒——跑得慢还不降低风险。
    """
    global _last_request_at
    if _last_request_at:
        elapsed = time.monotonic() - _last_request_at
        wait = config.PAGE_INTERVAL_SEC - elapsed
        if wait > 0:
            log.debug("冷却 %.2fs（距上次导航 %.2fs）", wait, elapsed)
            time.sleep(wait)


@retry(stop=stop_after_attempt(config.RETRY_TIMES),
       wait=wait_exponential(multiplier=1, min=2, max=12),
       # 会话失效不重试：浏览器进程没了，重试一万次也是没
       retry=retry_if_not_exception_type(PageGone),
       reraise=True)
def _cli(*args: str, timeout: int = 120, throttle: bool = False) -> str:
    """调用 playwright-cli，返回 stdout。失败时抛出带 stderr 的异常。

    throttle=True 只给会向京东发请求的子命令（goto、open）用；
    eval/cookie-list 这类本地操作不受冷却约束，否则一轮采集全是等待。
    """
    global _last_request_at
    if throttle:
        _cooldown()
    cmd = [*_CLI, f"-s={SESSION}", *args]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        # 超时是常见故障（京东大页面 + 滚动懒加载），值得重试一次
        raise TimeoutError(f"playwright-cli 超时 {timeout}s: {' '.join(cmd)}") from exc
    finally:
        # 只有真的发过导航才更新计时，否则本地 eval 会把冷却窗口一直往后推
        if throttle:
            _last_request_at = time.monotonic()

    if proc.returncode != 0:
        err = (proc.stderr or "")[-800:]
        # 会话已关：playwright-cli 会报 "No such session" / "Target closed"
        # "Browser 'jd' is not open" 是最常见的一种：进程被杀或用户关窗。
        # 它不是临时故障，重试没有意义，必须让上层重开会话。
        if ("No such session" in err or "Target closed" in err
                or "has been closed" in err or "is not open" in err):
            raise PageGone(f"浏览器会话 {SESSION} 已失效，请重新打开：\n{err}")
        raise RuntimeError(f"playwright-cli 失败: {' '.join(cmd)}\n{err}")
    return proc.stdout


def _eval_json(js: str) -> dict | list | None:
    """在页面里执行 JS 并把结果当 JSON 解析回来。"""
    out = _cli("eval", js)
    # playwright-cli 的 Result 段是 JSON 本体，前面有 "### Result" 标记
    idx = out.find("### Result")
    if idx < 0:
        return None
    body = out[idx + len("### Result"):]
    body = body.split("### Ran Playwright code")[0].strip()
    # 去掉可能的 ```json 包裹
    if body.startswith("```"):
        body = body.split("\n", 1)[1].rsplit("```", 1)[0]
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return None


def open_search(kw: str, page: int = 1) -> None:
    url = config.SEARCH_URL.format(kw=kw, page=page)
    # throttle：这是唯一真正向京东发搜索请求的地方，冷却只在这里生效
    _cli("goto", url, timeout=config.NAV_TIMEOUT_MS // 1000 + 60, throttle=True)


def _cookie_map(out: str) -> dict[str, str]:
    """把 cookie-list 的输出解析成 {name: value}。

    输出形如 `unick=qmb2817... (domain: .jd.com, path: /)`。
    value 里也可能含 '='，所以只按第一个 '=' 切分。
    """
    cookies: dict[str, str] = {}
    for line in out.splitlines():
        line = line.strip()
        if "=" not in line:
            continue
        name, _, rest = line.partition("=")
        cookies[name.strip()] = rest.split(" (domain:", 1)[0].strip()
    return cookies


def is_logged_in() -> bool:
    """登录态判据：浏览器会话里有京东的登录凭据 Cookie。

    早期实现看页面正文里的「我的订单」文案。那个文案只出现在搜索页顶部导航，
    京东首页的 innerText 取不到，判据因此跟着当前停在哪个页面漂移，
    会出现「Cookie 明明在、却报未登录」的假阴性（实测首页 hasOrder=false、
    搜索页 hasOrder=true，同一个会话两个答案）。
    现在改读 Cookie：Cookie 是浏览器级状态，与当前页面无关。
    """
    cookies = _cookie_map(_cli("cookie-list", "--domain=jd.com"))
    hit = [n for n in _LOGIN_COOKIES if cookies.get(n)]
    if hit:
        log.debug("登录凭据 Cookie：%s", "、".join(hit))
        return True
    log.warning("未找到登录凭据 Cookie（需要 %s 中任一）", "、".join(_LOGIN_COOKIES))
    return False


def ensure_session() -> None:
    """确保浏览器会话活着，并且挂着登录态 profile。

    浏览器进程被用户关掉或机器重启后，playwright-cli 的会话就没了，
    但 profile 目录里的 Cookie 还在——重新 open 一次就恢复登录态。
    没有这一步，scheduler 每天定时跑时若浏览器没开着，只能记一行 error。

    必须带 --headed：headless 模式的 UA 是 HeadlessChrome/153.0.0.0，
    京东按这个特征直接拦搜索接口，返回「访问频繁」，与 Cookie 是否有效无关。
    实测同一 profile 同一 Cookie，headless 被拦、headed 命中 30 条。
    """
    try:
        _cli("eval", "() => 1", timeout=60)
        return
    except PageGone:
        pass
    log.info("浏览器会话未运行，用 %s 重开（登录态常驻 profile）", config.PROFILE_DIR)
    open_args = ["--profile", config.PROFILE_DIR, "open"]
    if config.HEADED:
        open_args.append("--headed")
    open_args.append("https://www.jd.com/")
    # open 会真的访问 jd.com，算一次导航请求，要进冷却窗口
    _cli(*open_args, timeout=180, throttle=True)
    log.info("      会话已重开")


_SCRAPE_JS = """() => {
  const cards = Array.from(document.querySelectorAll('%s'));
  const rows = cards.map(c => {
    // 标题：卡片内所有 [title] 里最长的那串。卡片里还有"5万+条评价"这类 title，取最长可避开
    let title = '';
    for (const n of c.querySelectorAll('%s')) {
      const t = (n.getAttribute('title') || '').trim();
      if (t.length > title.length) title = t;
    }
    // 价格：可能是 "¥7436.65"（三位带小数），也可能是 "¥7428"（无小数）
    const pe = c.querySelector('%s');
    let price = null;
    if (pe) {
      const m = pe.textContent.replace(/\\s/g, '').match(/(\\d+)(?:\\.(\\d+))?/);
      if (m) price = parseFloat(m[1] + (m[2] ? '.' + m[2] : ''));
    }
    const se = c.querySelector('%s');
    const ve = c.querySelector('%s');
    const vol = ve ? ve.textContent.trim() : '';
    const cm = vol.match(/([\\d.]+[万wW]?\\+?)\\s*条评价/);
    return {
      sku: c.getAttribute('data-sku'),
      title: title,
      price: price,
      shop: se ? se.textContent.trim() : '',
      comment: cm ? cm[1] : '',
      volume: vol,
    };
  });
  const t = document.body.innerText;
  return {count: rows.length, title: document.title,
          bodyHead: t.slice(0, 160), items: rows,
          blocked: t.includes('访问频繁') || document.title.includes('京东验证')};
}""" % (config.SEL_ITEM, config.SEL_TITLE, config.SEL_PRICE,
        config.SEL_SHOP, config.SEL_VOLUME)


def scrape_current_page() -> dict:
    """抓当前页。返回 {count, title, bodyHead, items}。"""
    res = _eval_json(_SCRAPE_JS)
    return res if isinstance(res, dict) else {"count": 0, "items": []}


def scroll_to_load() -> None:
    """京东商品列表懒加载：分步滚动到底部再回顶，让全部图片与价格渲染。"""
    for i in range(config.SCROLL_STEPS):
        _cli("eval", f"() => {{window.scrollTo(0, document.body.scrollHeight * {(i + 1)} / {config.SCROLL_STEPS}); return 1;}}")
        time.sleep(config.SCROLL_WAIT_MS / 1000)
    _cli("eval", "() => {window.scrollTo(0, 0); return 1;}")


def search_keyword(kw: str, pages: int = config.MAX_PAGES) -> list[dict]:
    """抓一个关键词的前 N 页。

    两种冷却不能混为一谈：
    PAGE_INTERVAL_SEC 是同一关键词内翻页的间隔，KEYWORD_INTERVAL_SEC 是换关键词的间隔。
    旧实现在页循环末尾 sleep(KEYWORD_INTERVAL_SEC)，等于把"换关键词"的等待
    错用在"翻页"上，而多个关键词之间反而没有间隔——风控最先打的就是这里。

    **页间去重是必需的，不是保险**：京东 2026 版搜索页在滚动加载模式下，
    URL 的 page 参数几乎不生效——实测 page=1 与 page=2 各 60 条，
    sku 交集 56 个（95%）。不去重就会把同一批商品记两遍，
    清洗阶段"重复"数暴涨、有效条数腰斩，比价结论跟着失真。
    这里按 sku 跨页去重，并在重叠过半时告警——那说明 page 参数已失效，
    继续翻页只是白打请求、加速风控。
    """
    all_rows: list[dict] = []
    seen: set[str] = set()
    for page in range(1, pages + 1):
        log.debug("    第 %s 页…", page)
        open_search(kw, page)
        # 导航间隔已由 _cli 的 throttle 保证，这里只等 React 把列表渲染出来
        time.sleep(config.SCROLL_WAIT_MS / 1000)
        scroll_to_load()
        res = scrape_current_page()
        cnt = res.get("count", 0)
        log.debug("      命中 %s 个商品（title=%s）", cnt, res.get("title"))
        if cnt == 0:
            # 0 命中有两种含义：被风控拦了，或这页真的没有商品。
            # 不区分就会在风控状态下把剩下的页数全打完，只会让冷却窗口更长。
            if res.get("blocked"):
                raise RiskBlocked(f"第 {page} 页被京东风控拦截（页面提示「访问频繁」）")
            log.warning("      第 %s 页 0 命中，页面首段文本：%s",
                        page, res.get("bodyHead", "")[:120])
            break
        items = res.get("items", [])
        fresh = [r for r in items if str(r.get("sku") or "") not in seen]
        dup = len(items) - len(fresh)
        if items and dup / len(items) > 0.5:
            log.warning("      第 %s 页与前面重复 %d/%d 条（page 参数可能已失效），"
                        "继续翻页只会白打请求", page, dup, len(items))
        seen.update(str(r.get("sku") or "") for r in items)
        for r in fresh:
            r["keyword"] = kw
            r["page"] = page
        all_rows.extend(fresh)
        log.debug("      本页新增 %s 条（去重掉 %s 条）", len(fresh), dup)
    return all_rows


def load_raw(path=None) -> list[dict]:
    """从 data/raw.jsonl 读已抓好的数据，跳过联网。

    存在理由：京东一页要滚 6 次、整轮约 1 分钟，且风控随时可能翻脸。
    数据一旦落盘，清洗/入库/出图的重跑不该再打一次目标站。
    每行一个商品对象，必须含 keyword 与 page 两个来源标记。
    """
    path = path or (config.DATA_DIR / "raw.jsonl")
    rows: list[dict] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    # 离线模式只有这一次 I/O，条数必须让用户看见，因此记 info 而非 debug
    log.info("      从 %s 读入 %d 条", path, len(rows))
    return rows


def save_raw(rows: list[dict], path=None) -> None:
    """把本轮联网抓到的原始数据落盘，供 --offline 重跑。

    没有这一步，--offline 就永远是死的：load_raw 存在但没有任何地方写，
    raw.jsonl 只会停留在某次手工导出的旧快照上。实测踩过——
    联网抓了 120 条新数据，--offline 却仍然重放 2026-12-16 的 102 条。
    每行一个商品对象，字段保持 search_keyword 的原始输出，不清洗、不改写。
    """
    path = path or (config.DATA_DIR / "raw.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    log.info("      原始数据已落盘 %d 条 → %s", len(rows), path)


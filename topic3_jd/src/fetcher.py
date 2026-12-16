"""
[INPUT]: 依赖 config 的登录态 profile、选择器候选与限速参数；通过 playwright-cli 子进程驱动真实 Chrome
[OUTPUT]: 导出 search_keyword(kw, pages) 返回原始 list[dict]；导出 is_logged_in() 判断登录态
[POS]: topic3_jd 的采集层。京东搜索页是 React 渲染且强反爬，因此走真实浏览器而非 requests
[PROTOCOL]: 更新本头后同步检查 topic3_jd/CLAUDE.md
"""

import json
import subprocess
import time

import config

SESSION = "jd"


def _cli(*args: str, timeout: int = 120) -> str:
    """调用 playwright-cli，返回 stdout。失败时抛出带 stderr 的异常。"""
    cmd = ["playwright-cli", f"-s={SESSION}", *args]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"playwright-cli 失败: {' '.join(cmd)}\n{proc.stderr[-800:]}")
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
    _cli("goto", url, timeout=config.NAV_TIMEOUT_MS // 1000 + 60)


def is_logged_in() -> bool:
    """登录态判据：页面上存在「我的订单」或昵称，且不出现登录链接。"""
    res = _eval_json(
        "() => {const t=document.body.innerText;"
        "return {hasOrder: t.includes('我的订单'),"
        " hasLogin: t.includes('你好，请登录'),"
        " title: document.title};}")
    if not isinstance(res, dict):
        return False
    return bool(res.get("hasOrder")) and not res.get("hasLogin")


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
  return {count: rows.length, title: document.title,
          bodyHead: document.body.innerText.slice(0, 160), items: rows};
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
    """抓一个关键词的前 N 页。每页之间强制冷却。"""
    all_rows: list[dict] = []
    for page in range(1, pages + 1):
        print(f"    第 {page} 页…")
        open_search(kw, page)
        time.sleep(config.PAGE_INTERVAL_SEC)
        scroll_to_load()
        res = scrape_current_page()
        cnt = res.get("count", 0)
        print(f"      命中 {cnt} 个商品（title={res.get('title')}）")
        if cnt == 0:
            print(f"      页面首段文本：{res.get('bodyHead', '')[:120]}")
            break
        for r in res.get("items", []):
            r["keyword"] = kw
            r["page"] = page
        all_rows.extend(res.get("items", []))
        time.sleep(config.KEYWORD_INTERVAL_SEC)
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
    print(f"      从 {path} 读入 {len(rows)} 条")
    return rows

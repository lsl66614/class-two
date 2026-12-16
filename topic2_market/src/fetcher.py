"""
[INPUT]: 依赖 config 的 URL 模板与限速参数；依赖 requests/tenacity/bs4
[OUTPUT]: 导出 fetch_page(cat_id, prov_id, page) 返回解析后的 list[dict]，含原始四字段与页码
[POS]: topic2_market 的采集层。只做"拿 HTML → 抽 li.market-list-item → 四字段"，单位换算与异常判定交给 clean
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import re
import time

import requests
from bs4 import BeautifulSoup
from tenacity import retry, stop_after_attempt, wait_exponential

import config

# 页面把四个字段写成同级 span，class 分别是 time/product/place/price
_FIELDS = ("time", "product", "place", "price")


@retry(stop=stop_after_attempt(config.RETRY_TIMES),
       wait=wait_exponential(multiplier=1, min=2, max=12),
       reraise=True)
def _get_html(url: str) -> str:
    resp = requests.get(url, headers=config.HEADERS, timeout=config.TIMEOUT)
    # 503 是惠农网的限流信号，不是永久失败：必须停下来冷却，硬重试只会延长封禁
    if resp.status_code == 503:
        print(f"      [限流] 503，冷却 {config.RATE_LIMIT_BACKOFF}s")
        time.sleep(config.RATE_LIMIT_BACKOFF)
    resp.raise_for_status()
    resp.encoding = "utf-8"
    return resp.text


def parse_page(html: str, page: int) -> tuple[list[dict], int]:
    """解析一页。返回 (记录列表, 页面声明的总条数)。"""
    soup = BeautifulSoup(html, "lxml")

    total = 0
    m = re.search(r"共\s*(\d+)\s*条", soup.get_text(" ", strip=True))
    if m:
        total = int(m.group(1))

    rows = []
    for li in soup.select("li.market-list-item"):
        spans = {}
        for cls in _FIELDS:
            node = li.select_one(f"span.{cls}")
            spans[cls] = node.get_text(strip=True) if node else None
        # 四字段全空说明是占位骨架，跳过
        if not any(spans.values()):
            continue
        rows.append({
            "trade_date": spans["time"],
            "product": spans["product"],
            "place": spans["place"],
            "price_raw": spans["price"],
            "page": page,
        })
    return rows, total


def fetch_page(cat_id: int, prov_id: int, page: int) -> tuple[list[dict], int]:
    """抓一页，返回 (记录, 总条数)。每次请求前强制冷却。"""
    time.sleep(config.PAGE_INTERVAL_SEC)
    url = config.BASE_URL.format(cat=cat_id, prov=prov_id, page=page)
    html = _get_html(url)
    return parse_page(html, page)


def crawl(cat_name: str, cat_id: int, prov_name: str, prov_id: int,
          max_pages: int = config.MAX_PAGES) -> list[dict]:
    """按页翻，直到没有数据、到达总页数或上限。"""
    all_rows: list[dict] = []
    total = None
    for page in range(1, max_pages + 1):
        rows, page_total = fetch_page(cat_id, prov_id, page)
        if total is None:
            total = page_total
        print(f"    p{page}: {len(rows)} 条（声明总数 {page_total}）")
        if not rows:
            break
        for r in rows:
            r["category"] = cat_name
            r["province_filter"] = prov_name
        all_rows.extend(rows)
        if total is not None and len(all_rows) >= total:
            break
    return all_rows

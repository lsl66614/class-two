"""
[INPUT]: 依赖 config 的 URL 模板、限速参数、登录墙文案、请求预算；依赖 requests/tenacity/bs4；依赖 logging 取子 logger
[OUTPUT]: 导出 RateLimited / LoginWall / BudgetExhausted 三个异常；
          reset_budget(limit) / budget_left() 管理请求预算；
          导出 parse_page(html, page)、fetch_page(cat_id, breed_id, prov_id, page)、
          crawl(cat_name, cat_id, breed_name, breed_id, prov_name, prov_id, max_pages, start_page, already_got)
[POS]: topic2_market 的采集层。只做"拿 HTML → 抽 li.market-list-item → 四字段 + 页状态"，
       单位换算与异常判定交给 clean。stop_reason 九种必须分开报（reached_total / max_pages /
       login_wall / no_data / structure_changed / rate_limited / budget_exhausted / http_error /
       network_error）：503 与 429 都归 rate_limited；HTTPError 归 http_error 且 tenacity 不重试；
       0 条且无声明总数是 structure_changed（页面改版/被拦截），有声明 0 是 no_data。
       续抓必须传 already_got（续抓前已累计的条数），reached_total 才按 already_got + 本次行数判，
       否则会多打一页并被记成 no_data。
       逐页明细走 debug，组合级结论由 main 记 info
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
"""

import logging
import re
import time

import requests
from bs4 import BeautifulSoup
from tenacity import (retry, retry_if_not_exception_type, stop_after_attempt,
                      wait_exponential)

import config

log = logging.getLogger(__name__)

# 页面把四个字段写成同级 span，class 分别是 time/product/place/price
_FIELDS = ("time", "product", "place", "price")


class RateLimited(Exception):
    """命中 503 配额封禁。这是整轮必须停下的信号，不是单请求可重试的失败。"""


class LoginWall(Exception):
    """第 6 页起的登录墙。不是错误，是平台展示上限，调用方据此正常收尾。"""


class BudgetExhausted(Exception):
    """本轮请求预算用尽。主动停手比撞 503 好：撞上后要冷却 600s 才恢复。"""


# ---- 请求预算 ----
# 实测（.probe/probe_quota.py）：冷却 600s 后 10s 间隔连打 9 个全 200，第 10 个 503。
# 与其等撞墙，不如自己数着打。预算用完就抛 BudgetExhausted，由 main 冷却后开新一轮。
_budget = {"used": 0, "limit": config.REQUEST_BUDGET}


def reset_budget(limit: int | None = None) -> None:
    """开新一轮窗口：清零计数。main 在每次冷却结束后调用。"""
    _budget["used"] = 0
    if limit is not None:
        _budget["limit"] = limit


def budget_left() -> int:
    return max(0, _budget["limit"] - _budget["used"])


@retry(stop=stop_after_attempt(config.RETRY_TIMES),
       wait=wait_exponential(multiplier=1, min=2, max=12),
       # 503 / 登录墙 / 预算用尽都不重试：503 是配额封禁，重试只会延长封禁；
       # 登录墙是稳定的展示上限，重试一万次也是墙；预算用尽重试必然再抛。
       # HTTPError（404/403/500…）也是稳定结果：404 的品种 ID 重试三次还是 404，
       # 还会白烧 3 份预算，交给 crawl 记 http_error 跳过该组合。
       retry=retry_if_not_exception_type((RateLimited, LoginWall, BudgetExhausted,
                                          requests.HTTPError)),
       reraise=True)
def _get_html(url: str) -> str:
    if _budget["used"] >= _budget["limit"]:
        raise BudgetExhausted(f"本轮预算 {_budget['limit']} 已用完")
    _budget["used"] += 1
    resp = requests.get(url, headers=config.HEADERS, timeout=config.TIMEOUT)
    # 503 是惠农网的配额封禁信号；429 是标准的"请求过多"，同样走整轮冷却。
    # 旧实现在这里 sleep 后 raise_for_status，让 tenacity 再重试 3 次，每次又撞 503，
    # 把封禁拖得更长。改为直接抛专用异常，由调用方整轮停下并冷却。
    if resp.status_code in (503, 429):
        raise RateLimited(f"{resp.status_code} 配额封禁：{url}")
    resp.raise_for_status()
    resp.encoding = "utf-8"
    return resp.text


def is_login_wall(soup: BeautifulSoup) -> bool:
    """判定当前页是否被登录墙拦住。

    正常页也带同一个 div.m-dialog 节点，只是 style 里有 display:none。
    墙的形态是：列表 0 条 + 弹窗可见（无 display:none）+ 弹窗文案是"继续浏览，请登录"。
    只查节点存在会把正常页误判成墙。
    """
    if soup.select("li.market-list-item"):
        return False
    dialog = soup.select_one("div.m-dialog")
    if dialog is None:
        return False
    style = (dialog.get("style") or "").replace(" ", "").lower()
    if "display:none" in style:
        return False
    return config.LOGIN_WALL_TEXT in dialog.get_text(" ", strip=True)


def parse_page(html: str, page: int) -> tuple[list[dict], int | None, bool]:
    """解析一页。返回 (记录列表, 声明总条数, 是否登录墙)。

    总条数缺失（None）与总条数为 0 是两件事：前者是墙或页面结构变了，
    后者是该组合真的没有行情。调用方必须能区分。
    """
    soup = BeautifulSoup(html, "lxml")

    total = None
    m = re.search(r"共\s*(\d+)\s*条", soup.get_text(" ", strip=True))
    if m:
        total = int(m.group(1))

    wall = is_login_wall(soup)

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
    return rows, total, wall


def fetch_page(cat_id: int, breed_id: int, prov_id: int,
               page: int) -> tuple[list[dict], int | None, bool]:
    """抓一页，返回 (记录, 总条数, 是否登录墙)。每次请求前强制冷却。

    503 直接抛 RateLimited 给上层，不在这里重试。
    """
    time.sleep(config.PAGE_INTERVAL_SEC)
    url = config.BASE_URL.format(cat=cat_id, breed=breed_id, prov=prov_id, page=page)
    html = _get_html(url)
    return parse_page(html, page)


def crawl(cat_name: str, cat_id: int, breed_name: str, breed_id: int,
          prov_name: str, prov_id: int,
          max_pages: int = config.MAX_PAGES,
          start_page: int = 1,
          already_got: int = 0) -> dict:
    """按页翻，直到登录墙、无数据、到达声明总数、页数上限或预算用尽。

    返回结构化结果而不是裸列表：调用方要能报告"这个组合为什么只有 N 条"——
    是登录墙、是真没数据、还是中途被配额打断。三者对报告的意义完全不同。

    stop_reason 取值：reached_total / max_pages / login_wall / no_data /
    structure_changed（0 条且无声明总数，疑似改版）/ rate_limited（503/429）/
    budget_exhausted（自己数满预算）/ http_error（4xx/5xx）/ network_error。

    RateLimited / BudgetExhausted 不在这里吞掉：整轮采集应该停下，
    由 main 决定是冷却后继续还是收尾。半截数据照常返回（rows 已收集的部分），
    由 main 决定要不要入库——丢了就白花配额了。

    start_page 让被预算打断的组合从断点续抓，而不是下一轮从头再花一遍配额。
    already_got 是续抓前该组合已累计收到的条数（断点 resume_meta 的 got）：
    len(all_rows) 只算本次从 start_page 起收到的行，不加上它，
    already_got + len(all_rows) >= total 永远不成立——12-18 青苹果续抓就因此
    多打了第 3 页（0 条）并被记成 no_data。start_page == 1 时传 0。
    """
    all_rows: list[dict] = []
    total = None
    stop_reason = "max_pages"
    pages_done = start_page - 1

    try:
        for page in range(start_page, max_pages + 1):
            rows, page_total, wall = fetch_page(cat_id, breed_id, prov_id, page)
            pages_done = page
            if total is None:
                total = page_total

            if wall:
                stop_reason = "login_wall"
                log.debug("    p%s: 登录墙（列表 0 条，弹窗可见）", page)
                break
            if not rows:
                # 非墙且 0 条：要分清两件完全不同的事——
                # page_total is None 说明连「共 N 条」都没解析到，页面大概率改版
                # 或被换成了验证页（结构变了）；page_total == 0 才是平台确认
                # 该组合没有行情（no_data）。混成一个词，改版会被静默吞掉。
                if page_total is None:
                    stop_reason = "structure_changed"
                    log.warning("    %s/%s 页面结构异常：0 条且无声明总数（%s 第 %d 页）",
                                breed_name or "全国", prov_name,
                                "疑似改版或拦截页", page)
                else:
                    stop_reason = "no_data"
                    log.debug("    p%s: 0 条（声明总数 %s）", page, page_total)
                break

            log.debug("    p%s: %s 条（声明总数 %s）", page, len(rows), page_total)
            for r in rows:
                r["category"] = cat_name
                r["breed_filter"] = breed_name
                r["province_filter"] = prov_name
            all_rows.extend(rows)

            if total is not None and already_got + len(all_rows) >= total:
                stop_reason = "reached_total"
                break
    except BudgetExhausted as e:
        # 自己数满预算（不是撞墙）：和真 503 分开报，报告才能分清「配额吃紧」
        # 与「本轮打满」。两者由 main 同样按冷却处理。
        stop_reason = "budget_exhausted"
        log.warning("    %s/%s 本轮预算用尽：%s（已收 %s 条，停在第 %s 页）",
                    breed_name or "全国", prov_name, e, len(all_rows), pages_done)
    except RateLimited as e:
        stop_reason = "rate_limited"
        log.warning("    %s/%s 提前结束：%s（已收 %s 条，停在第 %s 页）",
                    breed_name or "全国", prov_name, e, len(all_rows), pages_done)
    except requests.HTTPError as e:
        # 4xx/5xx（503/429 已在上面的 _get_html 里抛 RateLimited）是稳定结果：
        # 404 的品种 ID / 403 / 500 重试一万次也一样。HTTPError 是 RequestException
        # 的子类，不先接住会被当成 network_error 走 main 的 120s 重试循环——
        # 一个失效的品种 ID 就能把整轮卡死。
        stop_reason = "http_error"
        log.warning("    %s/%s HTTP 错误：%s（已收 %s 条，停在第 %s 页）",
                    breed_name or "全国", prov_name, e, len(all_rows), pages_done)
    except requests.RequestException as e:
        # 网络抖动（连接被重置/DNS/超时）：tenacity 已试满 3 次。
        # 半截数据照常交回，调用方冷却后从断点续抓——不能让一次网络抖动
        # 把整轮已采的数据崩没了（实测 2026-12-17：ConnectionError 穿透到顶层，
        # 进程崩溃，31 组合运行的全部数据丢失）。
        stop_reason = "network_error"
        log.warning("    %s/%s 网络中断：%r（已收 %s 条，停在第 %s 页）",
                    breed_name or "全国", prov_name, e, len(all_rows), pages_done)

    return {"rows": all_rows, "declared_total": total,
            "stop_reason": stop_reason, "pages": pages_done}

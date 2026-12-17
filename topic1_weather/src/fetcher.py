"""
[INPUT]: 依赖 config 的 API 地址、请求头与冷却秒数；依赖 requests/tenacity 做带退避的 HTTP 调用
[OUTPUT]: 导出 fetch_forecast() 返回 7 天预报原始 dict、fetch_now() 返回实时观测原始 dict、
          BusinessError（不可重试的业务错误）
[POS]: topic1_weather 的采集层，只负责"把 JSON 拿回来"，不做任何字段裁剪与清洗；上层 pipeline 消费其返回值
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import logging
import time

import requests
from tenacity import retry, retry_if_not_exception_type, stop_after_attempt, wait_exponential

import config

log = logging.getLogger(__name__)

# 上一次请求的结束时刻。冷却按"两次请求之间"计算，而不是"调用前固定睡一次"。
_last_request_at = 0.0


class BusinessError(ValueError):
    """接口应答成功但业务失败（code != 0 / data 为空）。

    单独成类是为了让 tenacity 不重试它：站点号写错、接口改字段这类错误
    重试一百次也是同样的结果，只会白白多打几次目标、加剧 WAF 风险。
    """


def _cooldown() -> None:
    """保证与上一次请求至少间隔 COOLDOWN_SEC 秒。

    为什么不能像原来那样在 _get_json 外面写一句 time.sleep(COOLDOWN_SEC)：
    那样只保护了"第一次尝试"。重试间隔由 tenacity 决定（2/4/8 秒），
    第一次重试只等 2 秒——比设计的 3 秒还短，恰好撞进 WAF 的拦截窗口。
    冷却必须是"距上次请求的真实间隔"，所以放在重试内部、每次尝试之前。
    """
    global _last_request_at
    if _last_request_at:
        elapsed = time.monotonic() - _last_request_at
        wait = config.COOLDOWN_SEC - elapsed
        if wait > 0:
            log.debug("冷却 %.2fs（距上次请求 %.2fs）", wait, elapsed)
            time.sleep(wait)


@retry(stop=stop_after_attempt(config.RETRY_TIMES),
       wait=wait_exponential(multiplier=1, min=config.COOLDOWN_SEC, max=10),
       # 业务错误不重试：站点号无效、接口改字段，重试不会变好。
       # 网络类错误（连接失败、超时、5xx）照旧重试。
       retry=retry_if_not_exception_type(BusinessError),
       reraise=True)
def _get_json(url: str, params: dict | None = None) -> dict:
    global _last_request_at
    _cooldown()
    try:
        resp = requests.get(url, params=params, headers=config.HEADERS,
                            timeout=config.TIMEOUT)
        resp.raise_for_status()
        payload = resp.json()
    finally:
        # 成功或失败都要记：失败的那次请求同样打到了目标，同样要算进冷却
        _last_request_at = time.monotonic()

    # 接口用 code=0 + msg=success 表示成功，data 为空说明站点号无效
    if payload.get("code") != 0 or not payload.get("data"):
        raise BusinessError(f"接口返回异常: {payload}")
    return payload


def fetch_forecast(station: str = config.STATION_ID) -> dict:
    """抓 7 天预报。返回 data 节点：{location:{...}, daily:[...]}"""
    return _get_json(config.API_FORECAST, {"stationid": station})["data"]


def fetch_now(station: str = config.STATION_ID) -> dict:
    """抓实时观测。返回 data 节点：{location, now, alarm, lastUpdate}"""
    return _get_json(config.API_NOW.format(station=station))["data"]

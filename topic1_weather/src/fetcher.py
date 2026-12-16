"""
[INPUT]: 依赖 config 的 API 地址与请求头；依赖 requests/tenacity 做带退避的 HTTP 调用
[OUTPUT]: 导出 fetch_forecast() 返回 7 天预报原始 dict、fetch_now() 返回实时观测原始 dict
[POS]: topic1_weather 的采集层，只负责"把 JSON 拿回来"，不做任何字段裁剪与清洗；上层 pipeline 消费其返回值
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import time

import requests
from tenacity import retry, stop_after_attempt, wait_exponential

import config


@retry(stop=stop_after_attempt(config.RETRY_TIMES),
       wait=wait_exponential(multiplier=1, min=2, max=10),
       reraise=True)
def _get_json(url: str, params: dict | None = None) -> dict:
    resp = requests.get(url, params=params, headers=config.HEADERS,
                        timeout=config.TIMEOUT)
    resp.raise_for_status()
    payload = resp.json()
    # 接口用 code=0 + msg=success 表示成功，data 为空说明站点号无效
    if payload.get("code") != 0 or not payload.get("data"):
        raise ValueError(f"接口返回异常: {payload}")
    return payload


def fetch_forecast(station: str = config.STATION_ID) -> dict:
    """抓 7 天预报。返回 data 节点：{location:{...}, daily:[...]}"""
    time.sleep(config.COOLDOWN_SEC)
    return _get_json(config.API_FORECAST, {"stationid": station})["data"]


def fetch_now(station: str = config.STATION_ID) -> dict:
    """抓实时观测。返回 data 节点：{location, now, alarm, lastUpdate}"""
    time.sleep(config.COOLDOWN_SEC)
    return _get_json(config.API_NOW.format(station=station))["data"]

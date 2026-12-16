# topic1_weather/ —— 课题一 城市天气与出行建议系统

> L2 | Parent: ../CLAUDE.md

抓中国气象局郑州站（57083）的 7 天预报与实时观测，清洗后入库，生成气温趋势、天气现象分布、
出行适宜度三张图，并按规则模板给出逐日出行建议。

## 成员

- `src/config.py`: 配置中枢。站点号、两个 API 端点、DSN、请求头、冷却秒数、温度阈值
- `src/fetcher.py`: 采集层。`fetch_forecast()` / `fetch_now()`，tenacity 退避重试，每次请求前冷却 3 秒
- `src/clean.py`: 清洗层。`clean_daily()` 把接口 daily 数组规整成表，记录每步剔除了什么
- `src/db.py`: 存储层。`forecast_daily` 与 `observation` 两张表，DDL 与幂等 upsert
- `src/advice.py`: 业务规则层。8 条阈值规则 + 适宜度打分 + 整体结论汇总
- `src/analyze.py`: 可视化层。气温双折线（含冰点标线）、天气现象饼图、适宜度条形图
- `src/main.py`: 编排入口。`run_once()` 串起五步，结果写 `output/result.json`
- `data/weather.db`: SQLite 库，由 `db.init_schema()` 首次运行时创建
- `output/`: 三张 HTML 图 + `result.json`

## 关键事实

- **页面有 WAF，接口没有**：`weather.cma.cn/web/weather/57083.html` 直连返回「WEB 应用防火墙」页，
  但 `/api/weather/view?stationid=57083` 与 `/api/now/57083` 不做校验，是唯一稳定入口
- **必须限速**：同一页面二次访问会被阻断，因此 `COOLDOWN_SEC = 3`
- `www.nmc.cn/rest/weather` 与 `weather.com.cn/data/cityinfo` 均已失效，不要回退到它们

## 运行

```bash
cd src && ../../.venv/Scripts/python.exe main.py
```

[PROTOCOL]: 更新本头后同步检查 ../CLAUDE.md

# topic1_weather/ —— 课题一 城市天气与出行建议系统

> L2 | Parent: ../CLAUDE.md

抓中国气象局郑州站（57083）的 7 天预报与实时观测，清洗后入库，生成气温趋势、天气现象分布、
出行适宜度、预报漂移四张图，并按规则模板给出逐日出行建议。

## 成员

- `src/config.py`: 配置中枢。站点号、两个 API 端点、DSN、请求头、冷却秒数、温度阈值、
  漂移分析阈值（`DRIFT_MIN_FETCH_DAYS`）、观测保留条数（`OBS_KEEP_ROWS`）
- `src/fetcher.py`: 采集层。`fetch_forecast()` / `fetch_now()`，tenacity 退避重试；
  **冷却在重试内部按"距上次请求的真实间隔"计算**，不是调用前睡一次
- `src/clean.py`: 清洗层。`clean_daily()` 把接口 daily 数组规整成表，记录每步剔除了什么
- `src/db.py`: 存储层。三张表：`forecast_daily`（最新快照，覆盖写）、`forecast_history`
  （每次采集追加，主键含 `fetched_date`）、`observation`（实时观测，带保留策略）
- `src/advice.py`: 业务规则层。12 条阈值规则 + 适宜度打分 + 整体结论汇总。
  规则条件签名为 `cond(row, hit)`，`hit` 让后续规则能排除已被覆盖的情况
- `src/drift.py`: 漂移分析层。读 `forecast_history`，比较同一目标日在不同采集日的预报差异，
  回答"12-16 报小雪、12-17 改成中雪了吗"
- `src/analyze.py`: 可视化层。气温双折线（含冰点标线）、天气现象饼图、适宜度条形图
- `src/logger.py`: 日志适配层。`setup(component)` 同时输出终端与 `logs/weather.log`
  （`TimedRotatingFileHandler` 按天切分，保留 30 天）。handler 装配在 `common/log_setup.py`，
  本层只决定自己的文件名与组件名
- `src/main.py`: 编排入口。`run_once()` 串起六步，结果写 `output/result.json`
- `src/scheduler.py`: 调度层。cron（07:00/19:00）或 interval 二选一，`--once` 立即跑一次
- `tests/test_advice.py`: 规则层回归测试，29 条断言
- `tests/test_drift.py`: 漂移分析回归测试，23 条断言（用临时库，不碰生产数据）
- `data/weather.db`: SQLite 库，由 `db.init_schema()` 首次运行时创建
- `logs/`: 按天切分的日志文件
- `output/`: 四张 HTML 图 + `result.json`

## 关键事实

- **页面有 WAF，接口没有**：`weather.cma.cn/web/weather/57083.html` 直连返回「WEB 应用防火墙」页，
  但 `/api/weather/view?stationid=57083` 与 `/api/now/57083` 不做校验，是唯一稳定入口
- **必须限速**：同一页面二次访问会被阻断，因此 `COOLDOWN_SEC = 3`
- `www.nmc.cn/rest/weather` 与 `weather.com.cn/data/cityinfo` 均已失效，不要回退到它们
- **冷却必须在重试内部**：tenacity 的重试间隔是 2/4/8 秒，若冷却写在重试外层，
  第一次重试只等 2 秒，比设计的 3 秒还短，正好撞进拦截窗口
- **快照表回答不了准确率问题**：`forecast_daily` 主键 `(station_id, forecast_date)`，
  重复预报走 UPDATE，旧记录永久丢失。要分析漂移/准确率必须读 `forecast_history`
- **漂移分析会降级**：只有 1 个采集日时，`forecast_history` 每个目标日只有一行，无从比较。
  此时 `drift.analyze()` 返回 `ready=False` 并在 `result.json` 里写明原因，不抛异常、不出图。
  **这是正常状态，不是错误**——首次部署、刚清库、或调度刚开始跑的第一天都会看到它

## result.json 关键字段

| 字段 | 含义 | 检查什么 |
| --- | --- | --- |
| `offline_ready` | 图表能否在无网机器上打开 | `false` 说明找不到 echarts.min.js，会白屏 |
| `stale` | 上次结果距今是否超过 12 小时 | `true` 说明调度可能已停 |
| `drift.ready` | 漂移分析是否有足够数据 | `false` 时看 `drift.reason` |
| `charts` | 各图路径 | 缺项说明该图数据不足被跳过 |

## 运行

```bash
cd src && ../../.venv/Scripts/python.exe main.py
cd src && ../../.venv/Scripts/python.exe scheduler.py --once   # 验证调度链路
cd .. && ../.venv/Scripts/python.exe tests/test_advice.py      # 规则测试
cd .. && ../.venv/Scripts/python.exe tests/test_drift.py       # 漂移测试
```

[PROTOCOL]: 更新本头后同步检查 ../CLAUDE.md

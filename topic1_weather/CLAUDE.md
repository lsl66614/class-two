# topic1_weather/ —— 课题一 城市天气与出行建议系统

> L2 | Parent: ../CLAUDE.md

抓中国气象局郑州站（57083）的 7 天预报与实时观测，清洗后入库，生成气温趋势、天气现象分布、
出行适宜度、预报漂移四张图，按规则模板给出逐日出行建议，并把气象台的官方预警并入结论。
产出 `result.json`（机器读）与 `report.md`（人读）。

## 成员

- `src/config.py`: 配置中枢。站点号、两个 API 端点、DSN、请求头、冷却秒数、温度阈值、
  漂移分析阈值（`DRIFT_MIN_FETCH_DAYS`）、观测保留条数（`OBS_KEEP_ROWS`）、
  调度参数（`SCHEDULE_MODE`/`SCHEDULE_CRON_HOURS`/`SCHEDULE_INTERVAL_HOURS`/`MISFIRE_GRACE_SEC`）、
  **陈旧阈值 `STALE_HOURS` 由调度周期推导**（`_schedule_period_hours() × STALE_MULTIPLIER`），
  不写死数字
- `src/fetcher.py`: 采集层。`fetch_forecast()` / `fetch_now()`，tenacity 退避重试；
  **冷却在重试内部按"距上次请求的真实间隔"计算**，不是调用前睡一次；
  导出 `BusinessError`——接口 `code != 0` 属于业务错误，**不重试**（见关键事实）
- `src/clean.py`: 清洗层。`clean_daily()` 把接口 daily 数组规整成表，记录每步剔除了什么。
  三个对抗性修复（2026-12-19）：风字段缺失用 object dtype 兜底不崩（接口改版少回字段
  不该让整轮采集死掉）；日期步剔光全部行时置 `all_dates_bad=True` 报警签名（平台改
  日期格式的静默全剔）；空输入也交同构 report（`clean` 键必须有，main 无条件读它）。
  空串→None 必须 object dtype + mask 赋值：pandas 3.x 的 str dtype 上
  `replace("", None)` 与 `.loc[mask]=None` 都产出 NaN 而不是 None，规则层判 `is None` 会漏
- `src/db.py`: 存储层。三张表：`forecast_daily`（最新快照，覆盖写 + 清理过期行）、
  `forecast_history`（每次采集追加，主键含采集时次与 `source`）、
  `observation`（实时观测，带保留策略）。另导出 `load_forecast()`（离线重跑读回快照）
  与 `last_fetched_at()`（标注数据继承来源）
- `src/advice.py`: 业务规则层。12 条阈值规则 + 适宜度打分 + 整体结论汇总。
  规则条件签名为 `cond(row, hit)`，`hit` 让后续规则能排除已被覆盖的情况。
  逐日输出含 `night_text`——规则层判降水看的是白天 + 夜间合并文本，
  只留白天会出现"命中雨雪标签、但显示晴"的矛盾
- `src/alarm.py`: 官方预警层。`parse_alarms()` 规整接口 alarm 数组（severity 英文用于判分、
  signallevel 中文用于展示）；`match_days()` 按天气现象与数值把预警挂到**受影响的预报日**
  （不是发布日）；`apply()` 并入逐日建议——规则层已判出的现象只补文案不扣分，漏判的按级别补扣；
  `summarize()` 给整体结论并标记 `conflict`
- `src/drift.py`: 漂移分析层。读 `forecast_history`，比较同一目标日在不同采集时次的预报差异，
  回答"12-16 报小雪、12-17 改成中雪了吗"。两个门槛分开判：`fetch_days`（采集日，够不够分析）
  与 `fetch_slots`（采集时次，出图分组）。`sources` 字段统计 live/demo 时次
- `src/analyze.py`: 可视化层。气温双折线（含冰点标线）、天气现象饼图、适宜度条形图
- `src/report.py`: 报告层。只读 `result.json` 写 `output/report.md`，不重算任何数字。
  预警段落置顶——气象台已发布的东西比自算评分更权威
- `src/logger.py`: 日志适配层。`setup(component)` 同时输出终端与 `logs/weather.log`
  （`TimedRotatingFileHandler` 按天切分，保留 30 天）。handler 装配在 `common/log_setup.py`，
  本层只决定自己的文件名与组件名
- `src/main.py`: 编排入口。`run_once()` 联网六步、`run_offline()` 不联网重出图，
  两者共用 `_finish()` 做收尾。`--offline` 切到离线路径
- `src/scheduler.py`: 调度层，**薄适配层**。只定义作业体 `_job(station)`、作业名前缀
  `weather` 与日志组件名；触发方式、`misfire_grace_time`（读 `config.MISFIRE_GRACE_SEC`，600 秒）、
  启动时打印下次触发时间全部由 `common/scheduler_base.py` 装配。`--once` 立即跑一次
- `src/seed_drift_demo.py`: **演示数据种子**。以最近一次真实采集为基准向前回填若干采集日，
  让漂移图可演示。注入的行一律 `source='demo'`，`--purge` 可全清
- `tests/test_advice.py`: 规则层回归测试，37 条断言（含大风 6/9/10/11/12 级边界）
- `tests/test_alarm.py`: 预警层回归测试，43 条断言
- `tests/test_drift.py`: 漂移分析回归测试，40 条断言（含同一天两次采集的场景）
- `tests/test_db.py`: 存储层回归测试，19 条断言（快照清理、历史只追加、观测去重与保留）
- `tests/test_fetcher.py`: 采集层回归测试，12 条断言（业务错误不重试、网络错误要重试）
- `tests/test_seed.py`: 种子脚本回归测试，19 条断言（标 demo、purge 只删 demo、固定种子可复现）
- `tests/test_offline.py`: 离线重跑回归测试，23 条断言（不写库、不伪造统计、与联网口径一致）
- `tests/test_report.py`: 报告层回归测试，38 条断言
- `tests/test_adversarial.py`: 对抗性测试，17 条断言（2026-12-19 补）。字段缺失不崩、
  日期全剔报警签名、越界置空、插值、report 告警块端到端渲染
- `data/weather.db`: SQLite 库，由 `db.init_schema()` 首次运行时创建
- `logs/`: 按天切分的日志文件
- `output/`: 四张 HTML 图 + `result.json` + `report.md`

## 关键事实

- **页面有 WAF，接口没有**：`weather.cma.cn/web/weather/57083.html` 直连返回「WEB 应用防火墙」页，
  但 `/api/weather/view?stationid=57083` 与 `/api/now/57083` 不做校验，是唯一稳定入口
- **必须限速**：同一页面二次访问会被阻断，因此 `COOLDOWN_SEC = 3`
- `www.nmc.cn/rest/weather` 与 `weather.com.cn/data/cityinfo` 均已失效，不要回退到它们
- **冷却必须在重试内部**：tenacity 的重试间隔是 2/4/8 秒，若冷却写在重试外层，
  第一次重试只等 2 秒，比设计的 3 秒还短，正好撞进拦截窗口
- **业务错误不重试**：`code != 0` / `data` 为空抛 `BusinessError`，tenacity 配了
  `retry_if_not_exception_type(BusinessError)`。站点号写错时重试一百次也是同样结果，
  只会多打几次目标、加剧 WAF 风险。网络类错误（连接失败、超时、5xx、JSON 解析失败）照旧重试
- **快照表必须清理过期行**：`forecast_daily` 的语义是"最新一次预报"，不是"历次并集"。
  接口只返回 7 天，`upsert_forecast` 写完后要删掉不在本批次里的日期——
  否则表里会积累 8、9、10 行，而 main 用内存 df 所以看不出问题，
  一旦离线重跑或报告层读这张表，过期行立刻污染分析
- **快照表回答不了准确率问题**：`forecast_daily` 主键 `(station_id, forecast_date)`，
  重复预报走 UPDATE，旧记录永久丢失。要分析漂移/准确率必须读 `forecast_history`
- **历史表的 `fetched_date` 是采集时次，不是采集日**（`YYYY-MM-DD HH:MM`）。
  原先只精确到日，同一天 07:00 与 19:00 两次采集共用主键，后一次把前一次 UPDATE 掉——
  实测把 12-17 02:52 那次采集整个覆盖了，漂移分析永远凑不齐两个版本。
  `init_schema()` 会自动迁移旧库（依据 `fetched_at` 拼出时次）
- **漂移分析有两个门槛，含义不同**：`fetch_days`（采集**日**）少于 2 就降级——
  同一天内的多次采集是日内抖动，不是"隔天改口"；`fetch_slots`（采集**时次**）只决定出图几条线
- **预警按现象匹配日期，不按 effective 匹配**：`effective` 是预警发布时间，不是影响日期。
  12-17 上午发布的暴雪预警，影响的是 12-18 的预报。拿发布时间对日期会把预警挂错天
- **预警与预报可能口径打架**：实测 12-17 18:25 气象台发暴雪 + 道路结冰预警，
  而 7 天预报里一条降水都没有，两条预警挂不到任何预报日。此时 `alarms.conflict=True`，
  报告置顶提示"以官方预警为准"。**这是正常状态，不是匹配算法失败**——两个数据源时间口径本就不同
- **漂移分析会降级**：只有 1 个采集日时返回 `ready=False` 并在 `result.json` 里写明原因，
  不抛异常、不出图。**这是正常状态，不是错误**——首次部署、刚清库、或调度刚开始跑的第一天都会看到它

## 调度：三个参数必须跟着任务特性走

三个课题的 `scheduler.py` 结构相同，但参数不能照抄——它们取决于「多久采一次」与「一次采多久」。

**1. `STALE_HOURS` 必须由调度周期推导，不能写死。**

原先是 `STALE_HOURS = 12`，而 cron 是 07:00 与 19:00，间隔正好 12 小时。
`main` 用 `age > STALE_HOURS` 判定陈旧——**调度器晚启动 1 秒，19:00:01 就判 stale=True**。
健康系统天天喊狼来了，等于没有健康系统。

现在 `config.py` 末尾从调度配置反推：

```python
STALE_MULTIPLIER = 1.5
STALE_HOURS = _schedule_period_hours() * STALE_MULTIPLIER   # 12h × 1.5 = 18h
```

`_schedule_period_hours()` 在 cron 模式下取**相邻触发点的最大间隔**（含跨午夜那段），
interval 模式下直接取 `SCHEDULE_INTERVAL_HOURS`。改采集频率，阈值自动跟着改。

1.5 倍的含义是「漏掉一整次采集才算陈旧」。实测边界：19:00 准点 `stale=False`、
19:10 补跑 `False`、次日 07:00（漏一次）`True`。

**2. `misfire_grace_time` 要容得下一次任务的完整耗时。**

APScheduler 默认是 **1 秒**（不是 3 秒，`base.py` 的 `_job_defaults` 里写死）。
进程被挂起、机器休眠、上一轮任务超时都会产生 misfire；1 秒的宽限等于「一次都不许迟到」。
本课题一次采集 2 个请求 + 3 秒冷却 + 重试，实测 20 秒量级，取 **600 秒**。

**3. 启动时必须打印下次触发时间。**

`Job.next_run_time` 在 `scheduler.start()` 之前读取会抛 `AttributeError`
（`Job` 用 `__slots__`，启动前该槽未赋值；`hasattr` 会返回 `False` 而不抛）。
因此打印动作**只能在
`EVENT_SCHEDULER_STARTED` 监听器里做**——写在 `start()` 之前是死代码，
这正是原实现的缺陷：函数定义了一处、调用零处，日志里永远看不到调度是否真的起来了。

现在 `common/scheduler_base.run_forever()` 注册该监听器，启动即输出：

```
作业 weather_daily 触发器 cron[hour='7,19', minute='0'] 下次触发 2026-12-18 07:00:00+08:00
```

## 演示数据纪律

`seed_drift_demo.py` 注入的是**演示数据，不是真实采集**。三条硬约束：

1. 注入行一律 `source='demo'`，真实采集永远写 `live`（`insert_forecast_history` 缺省值）；
2. `--purge` 只删 `demo`，一行 `live` 都不碰；
3. 报告与 `result.json` 的 `drift.sources` 都显式声明演示时次，并给出去除命令。

隐藏演示数据等于伪造实验记录。报告里必须能读出"这 3 个时次里有 2 个是演示的"。

## result.json 关键字段

| 字段 | 含义 | 检查什么 |
| --- | --- | --- |
| `offline_ready` | 图表能否在无网机器上打开 | `false` 说明找不到 echarts.min.js，会白屏 |
| `offline_replay` | 本次是否离线重放 | `true` 说明没联网，`clean_report.inherited_from` 给出来源 |
| `stale` | 上次结果距今是否超过 `config.STALE_HOURS`（当前 18 小时） | `true` 说明调度可能已停 |
| `alarms.n` | 官方预警条数 | `0` 表示当前无预警 |
| `alarms.conflict` | 预警是否全部落不到预报日 | `true` 时报告置顶提示以官方为准 |
| `drift.ready` | 漂移分析是否有足够数据 | `false` 时看 `drift.reason` |
| `drift.sources.has_demo` | 漂移数据是否含演示时次 | `true` 时报告必须声明 |
| `charts` | 各图路径 | 缺项说明该图数据不足被跳过 |

## 运行

```bash
cd src && ../../.venv/Scripts/python.exe main.py              # 联网跑一次
cd src && ../../.venv/Scripts/python.exe main.py --offline    # 不联网，从库重出图
cd src && ../../.venv/Scripts/python.exe report.py            # 只重生成 report.md
cd src && ../../.venv/Scripts/python.exe scheduler.py --once  # 验证调度链路
cd src && ../../.venv/Scripts/python.exe seed_drift_demo.py --days 2   # 注入演示数据
cd src && ../../.venv/Scripts/python.exe seed_drift_demo.py --purge    # 清除演示数据

# 测试（八个文件，共 231 条断言）
cd .. && ../.venv/Scripts/python.exe tests/test_advice.py
cd .. && ../.venv/Scripts/python.exe tests/test_alarm.py
cd .. && ../.venv/Scripts/python.exe tests/test_drift.py
cd .. && ../.venv/Scripts/python.exe tests/test_db.py
cd .. && ../.venv/Scripts/python.exe tests/test_fetcher.py
cd .. && ../.venv/Scripts/python.exe tests/test_seed.py
cd .. && ../.venv/Scripts/python.exe tests/test_offline.py
cd .. && ../.venv/Scripts/python.exe tests/test_report.py
```

[PROTOCOL]: 更新本头后同步检查 ../CLAUDE.md

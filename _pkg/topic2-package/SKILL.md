# Skill: 惠农网农产品行情采集与地域差异分析（课题二）

> 加载本技能后，按此执行。数据源事实全部来自 2026-12-17~19 实测，**不要凭印象改 URL 或 ID**。

## 0. 这是什么

采集惠农网行情大厅（<https://www.cnhnb.com/hangqing/>）的**苹果 + 土豆**两个品类的报价，
清洗成「元/公斤」，入库后按品类/省份/城市/品种聚合，出 11 张离线可开的 HTML 图与一份报告。
官方要求落点：各省份同品种均价柱状图、同品种跨省价差、按品种的价格区间分布。

## 1. 环境准备

```bash
# Python 3.10+，以下用 uv 建 venv（无 pip 环境同义）
python -m venv .venv && .venv/Scripts/python -m pip install -r requirements.txt
# 或 uv：uv venv --python 3.12 && uv pip install -r requirements.txt
```

依赖：requests / beautifulsoup4 / lxml / pandas / sqlalchemy / pyecharts / apscheduler / tenacity。
SQLite 零配置即用；换 MySQL 只改 `topic2_market/src/config.py` 的 `DSN` 一行。

## 2. 数据源实测事实（改代码前必须重抓页面验证）

| 事实 | 值 / 结论 |
| --- | --- |
| URL 结构 | `/hangqing/cdlist-<品类ID>-<品种ID>-<省ID>-0-0-<页>/`。**品种 ID 在第 2 段**（紧跟品类），省 ID 在第 3 段；品种ID=0 不限品种，省ID=0 全国 |
| 页面形态 | **Nuxt 服务端渲染，没有独立 JSON 端点**。报价直接落在 HTML 的 `li.market-list-item`（四个 span：time/product/place/price）。官方参考的「Requests 请求 JSON 接口」在此站不存在，用 `requests.get` + BeautifulSoup 解析 DOM |
| 品类 ID | 苹果 `2001636`、土豆 `2001521`（从筛选控件 `<a href>` 解析，不是猜的） |
| 登录墙 | 第 6 页起列表 0 条 + 弹窗可见（无 `display:none`）+ 文案含「继续浏览，请登录」三条同时成立才算墙。正常页也带同一个 `m-dialog` 只是隐藏着 |
| 登录态可翻页 | 已登录（浏览器 Cookie）第 6 页起可继续翻；**采集器不带 Cookie，按未登录口径跑**，5 页够用 |
| 失效 ID 征兆 | 请求返回 302 到 `/404/`。拿不准的 ID 先 curl 一次确认返回的是行情页 |

## 3. 限流纪律（红线，撞一次 503 冷却 600 秒）

```
503 = 出口 IP 的滑动窗口配额（约 10 个请求/窗口），与品种无关、与登录态无关
实测：冷却 600s 后 10s 间隔连打 9 个全 200，第 10 个 503；150s 冷却不够
```

- `REQUEST_BUDGET = 9`：每轮主动只发 9 个请求（留 1 个余量），用尽就停
- `RATE_LIMIT_BACKOFF = 600`：每轮之间冷却 600 秒，**命中 503 整轮停下，绝不单请求重试**（重试只会延长封禁）
- `PAGE_INTERVAL_SEC = 10`：翻页间隔。真正决定成败的是「窗口内打几个 + 冷却多久」，不是间隔
- 429 与 503 同归 `RateLimited`
- 扩大样本靠**组合展开**（每个「品类×品种×省份」组合有独立的 5 页额度与独立声明总数），不是翻第 6 页
- 网络中断（连接重置/超时）≠ 配额：连续 5 次退出本轮、断点保留、退避 120→240→480→600 封顶

## 4. 采集流程（main.run_once 编排，顺序固定）

```
expand_combos()          # 品类×品种×省份 展开（默认 632；每日任务只跑「全国」79 个）
  → RunCheckpoint       # 断点：行逐条落盘 rows.jsonl、进度原子写 state.json、按采集日分区
  → fetcher.crawl()     # 逐组合翻页，stop_reason 九种必须分开报：
  → clean.clean()       # 元/斤×2→元/公斤、产地拆省市区、异常值剔除
  → db.upsert_quotes()  # 快照表 ON CONFLICT 幂等覆盖（含 province_filter）
  → db.insert_quote_history()  # 历史表只追加，主键含 fetched_date
  → db.query_stats()    # 十个聚合查询（全部带品类分组！）
  → analyze.render_*()  # 11 张图，走 common/chart_export.render_offline 离线化
  → report.py           # 读 result.json 写 report.md，数字不重算
```

**分层铁律**：采集层不裁剪字段、清洗层不做采集、存储层上层不写 SQL、新增数据源只改 `fetcher.py`。

## 5. 聚合口径（踩过的坑，全部有测试锁住）

- **所有榜单必须带 `category` 分组**：不分组会把土豆 1 元和苹果 10 元算进同一个省均值——那不是地域差异是品类差异（实测旧查询给出「内蒙古最低」，而内蒙古只有土豆）
- **`product == category` 的行不是品种**：全国口径抓到的没标品种报价，页面显示品类名。品种榜/coverage 必须 `WHERE product <> category`
- **城市榜按品类各取前 N**：直接 `head(15)` 会只剩样本多的品类
- **多品类榜单不能直接 head(N)**：先按品类分组再各取各的
- **样本下限**：省/品种/跨品类对比统一 5 条（`PROV_MIN_N`/`PRODUCT_MIN_N`/`CAT_PROV_MIN_N`），城市 2 条
- **同品种跨省**（官方核心要求）：按 `(品类,品种,省)` 分组，每省≥5 条，只留跨≥2 省的品种——剥离品种结构后的真地域差异
- **均价走势按采集日×品类**：混算全库均价会被品类结构带偏（实测混均价涨 21%，拆开是苹果 +3.5%、土豆 −12.7%）

## 6. 断点续抓（一轮实测 1 小时 43 分，中途死掉不能全丢）

- 行**逐条追加**写 `data/.checkpoint/rows.jsonl` 并 flush；进度**原子写** `state.json`（先 `.tmp` 再 `os.replace`）
- `append_rows` 写行之前先确认 state 存在——否则「行有状态无」会被判全新断点并清掉 rows
- 组合键是 `category|breed|prov` 不是下标（下标会随 --provinces 漂移）
- 按采集日分区：跨日不复用昨日断点（隔天行情已变）
- **增量入库**：每个组合提交一次（`ck.commit(_ingest)`），把「已抓没入库」的窗口缩到单组合；upsert 幂等所以失败继续采
- 续抓传 `already_got`：不传 `reached_total` 永远判不出来，会多打一页被记成 no_data
- 提前退出（连续 5 次网络中断 / 连续 3 个 structure_changed）→ `interrupted=True`，**不清断点**

## 7. 定时适配器（薄适配层模式）

```
topic2_market/src/scheduler.py   # 只定义：作业体 run_once_job()、作业名前缀、日志组件名
common/scheduler_base.py         # 装配：cron/interval 二选一、misfire 宽限、coalesce、启动打印下次触发
```

- **每日口径 `DAILY_PROVINCES = ("全国",)`**：79 组合 ≈ 1.5~2 小时。全量 632 组合要 12~14 小时会跨天撞次日任务
- `MISFIRE_GRACE_SEC = 7200`：必须大于单轮实测耗时（47~70 分钟），否则补跑没跑完就判又错过
- 作业体自己吞异常（`try/except + log.exception`），抛出去调度器会停掉整个作业
- **下次触发时间只能在 `EVENT_SCHEDULER_STARTED` 监听器里打印**：`start()` 前读 `Job.next_run_time` 抛 AttributeError（`__slots__`）
- 陈旧检测基准是**库内 `fetched_at`**，不是 result.json 的 generated_at（后者被离线重放刷新，基准会被洗掉）
- Windows 落地：计划任务每天 10:00 跑 `scheduler.py --once`（本机已建 `CrawlerTopic2Daily`）；Linux/macOS 用 cron 或 systemd timer，同理

## 8. 浏览器（验证用，不是采集依赖）

- 采集**不依赖任何浏览器**：requests + BeautifulSoup 直取 SSR HTML
- 需要浏览器时（复核页面结构、登录墙 A/B、截图证据）：**用你所在 agent 的内置浏览器**（Playwright/Puppeteer/CDP/ego 均可），打开行情页看 Network 确认无 JSON 端点、翻到第 6 页截登录墙
- 抓包证据落 `data/.probe/`（或等价目录），只作复核，不参与运行

## 9. 验证（267 条断言，改动后必须全跑）

**一键自检**（解压后第一条命令，四件事一次验完：依赖版本、267 条断言、
组合展开、出图链路；全部不联网不碰生产数据）：

```bash
python verify.py
```

等价的手工命令（单个测试文件单独跑时）：

```bash
cd topic2_market && ../.venv/Scripts/python.exe tests/test_clean.py          # 58
../.venv/Scripts/python.exe tests/test_checkpoint.py                        # 47
../.venv/Scripts/python.exe tests/test_incremental_commit.py                # 8
../.venv/Scripts/python.exe tests/test_stale.py                             # 14
../.venv/Scripts/python.exe tests/test_breed_prov.py                        # 23
../.venv/Scripts/python.exe tests/test_price_trend.py                       # 18
../.venv/Scripts/python.exe tests/test_fetcher_resilience.py                # 37
../.venv/Scripts/python.exe tests/test_breed_dist.py                         # 14
```

测试全部用临时库（`config.DSN` 指向 tempfile），不碰生产数据。改清洗规则、聚合口径、历史表写入后必须重跑对应测试。

## 10. 运行

```bash
cd topic2_market/src
python main.py                    # 全量 632 组合（12~14 小时，分多轮冷却）
python main.py --provinces 全国   # 79 组合轻量口径
python main.py --dry-run          # 只打印组合清单，不联网
python main.py --offline          # 从库读回重出图，不联网不新增
python report.py                  # 读 result.json 写 report.md
python scheduler.py --once        # 立即跑一次（真联网）
```

## 11. 交付硬要求

- 图表**离线可开**：HTML 引用本地 `assets/echarts.min.js`，走 `common/chart_export.render_offline`，不要直接 `chart.render()`
- `result.json` 的 `offline_ready=false` 就是白屏事故，`main` 会打警告
- 报告每个数字能指回 result.json 字段，缺字段留空不编造
- 原始数据落 `data/`，图表与 result.json 落 `output/`

## 12. 排障（症状 → 处置，按发生率排）

| 症状 | 处置 |
| --- | --- |
| **大面积 503** | 出口 IP 配额耗尽。停手，等 600 秒再发第一个请求（冷却 150s 不够，实测 600s 才完全恢复）。别重试——重试会延长封禁窗口。确认 `REQUEST_BUDGET=9` 没被改大 |
| **单个组合 503 后整轮停** | 正常设计：命中配额整轮停下冷却续抓，不是故障。看日志「命中配额限制，冷却 600s 后从 X 第 N 页续抓」即正确行为 |
| **第 6 页 0 条 + 弹窗可见** | 登录墙（未登录口径的展示上限），不是抓取失败。该组合按 5 页收尾，`stop_reason=login_wall`。要更多页需带 Cookie 的登录态，采集器默认不带 |
| **全部组合 0 条且 `declared=None`** | `structure_changed`：页面改版或被换成了验证页。连续 3 个组合触发会自动退出本轮保断点。用内置浏览器打开行情页复核 `li.market-list-item` 结构是否还在 |
| **404 / 302 到 /404/** | 品类或品种 ID 失效（曾把「秦脆」的 ID 101034 误当品类 ID 用）。重抓筛选控件的 `<a href>` 拿真实 ID，别凭印象填 |
| **页面有数据但解析 0 条** | 先查是不是登录墙误判：正常页也带 `m-dialog` 只是 `display:none`，判定要「0 条 + 弹窗可见 + 文案命中」三条同时成立 |
| **断点 `state.json` 损坏** | 当全新断点处理（不崩），已抓行若 `rows.jsonl` 完好会保留；损坏时从断点重跑该组合，配额代价可控。原子写（`.tmp` + `os.replace`）之后不该再出现 |
| **`result.json` 里 `stale=true`** | 库内 `fetched_at` 超过 30 小时没新采集——调度停了或一直撞 503。不是数据坏了，是没采到 |
| **走势图空串** | 历史表采集日 < 2 天。正常状态不是错误；每天定时采一次，攒够 2 天自动出图 |
| **测试挂了** | 先核对依赖精确版本（见 requirements.txt 的 == 段）；其次看失败断言对应的测试文件 docstring，它记录了那条规则的来龙去脉 |
| **`charts` 里某张图空串** | 该图数据不足被跳过（如单品类时跨品类图、样本 < 下限的榜单）。查 `result.json` 对应字段是否为空，不是 bug |

## 13. 验收清单（交付前逐项打勾）

- [ ] `verify.py` 全过（267 条断言 + 组合展开 + 出图链路）
- [ ] `main.py --offline` 后 `result.json` 的 `offline_ready=true`，11 张 HTML 双击可开
- [ ] `report.md` 每个数字能指回 result.json 字段
- [ ] 报告中「同品种跨省对比」与 `breed_prov_bar.html` 数字一致
- [ ] 定时任务已落地（cron/systemd/schtasks 任选），日志里能看到下次触发时间
- [ ] 采集日志里 `stop_reason` 分布合理（no_data 是平台确认无行情，不是失败）

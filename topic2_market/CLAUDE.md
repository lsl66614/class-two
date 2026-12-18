# topic2_market/ —— 课题二 农产品市场价格采集与地域差异分析

> L2 | Parent: ../CLAUDE.md

抓惠农网行情列表页的农产品报价（**苹果 + 土豆**两个品类），把「元/斤」统一成「元/公斤」，
拆出省/市/县三级产地，入库后按品类、省份、城市、品种做聚合，出八张图与一份 `report.md`。
跨品类对比是本课题的第二层结论：同为产地，苹果与土豆的价差结构完全不同。

## 成员

- `src/config.py`: 配置中枢。URL 模板、品类/品种/省份 ID 表（`CATEGORIES` 苹果 2001636 / 土豆 2001521，
  `BREEDS` 苹果 31 个品种 / 土豆 48 个品种）、DSN、限速、价格阈值、
  聚合样本下限（`PROV_MIN_N`/`PRODUCT_MIN_N`）、登录墙判定、调度参数
  （`SCHEDULE_MODE`/`SCHEDULE_CRON_HOURS`/`MISFIRE_GRACE_SEC`）
- `src/fetcher.py`: 采集层。`fetch_page()` / `crawl()`（支持 `start_page` 断点续抓），
  解析 `li.market-list-item` 的四个 span；请求预算 `reset_budget()` / `budget_left()`；
  `RateLimited` / `LoginWall` / `BudgetExhausted` 三种终止分开报，网络异常折成
  `network_error` 不崩整轮。逐页明细走 `log.debug`，组合级结论由 `main` 记 `log.info`
- `src/clean.py`: 清洗层。价格解析、斤→公斤换算、产地拆省市区、异常值剔除
- `src/db.py`: 存储层。两张表：`market_quote`（最新快照，唯一键 `(category, trade_date, product, place)` 幂等覆盖，
  含 `breed_filter` 列）、`market_quote_history`（每次采集的报价，主键含 `fetched_date`，只追加）。
  `query_stats()` 返回 `by_prov`/`by_product`/`by_city`（**均带 `品类` 列**）、`by_category`、`by_cat_prov`、
  `by_breed_prov`（**同品种跨省**，`GROUP BY 品类,品种,省 HAVING 条数>=PROV_MIN_N`，
  再用 `transform(nunique)>=2` 只留跨 ≥2 省的品种）、`coverage`（无阈值 distinct 覆盖数，
  供报告对比基线）、`price_trend`；`all_prices` 除品类外还取 `product AS 品种`，
  供品种级分箱。`last_fetched_at()` 给出库里最新真实采集时间（离线重放标注来源用）。
  三处过滤是硬约束：`by_product` 排除 `product = category` 的行（那是没标品种的混合报价，
  不是品种）；`by_cat_prov` 只留两品类都有样本的省份（单边省份画不出对比）；
  `by_breed_prov` 排除混合报价且只留跨 ≥2 省的品种（单省画不出省间差异）
- `src/analyze.py`: 可视化层。省份均价柱状、价格箱线、高价城市 TOP15、品种均价柱状、
  价格区间表与饼图、采集日均价走势（读历史表，单日降级）、品类均价柱、品类 × 省份对比、
  **同品种跨省均价对比**（`breed_prov_bar`）。单品类图
  （prov_bar/price_box/product_bar/city_top）只画样本最多的那个品类，
  `_dominant_category()` 负责挑选——混画会让土豆那几根柱子被压成贴地的线。
  `render_breed_prov_bar()` 另按「覆盖省份最多的品种」挑一个画（一套 y 轴只画一个品种，
  两个品种量级差会把矮的压扁），表格则由报告层列全。`price_bins_by_breed()` 按品种切箱，
  只留样本≥`PRODUCT_MIN_N` 的品种，键名「品类/品种」。
  四张图的标题由选中的品类动态生成，不硬编码「苹果」：样本最多的品类换成土豆时标题仍正确
- `src/logger.py`: 日志适配层。`setup(component)` 同时输出终端与 `logs/market.log`
  （按天切分，保留 30 天）。handler 装配在 `common/log_setup.py`
- `src/checkpoint.py`: **断点层**。一轮采集要跑 40~70 分钟、632 个组合，
  进程中途死掉原先会丢掉全部已抓行（`all_rows` 是 `main` 的局部变量，跑完才入库）。
  `RunCheckpoint` 按采集日分区，把行**逐条追加**写 `data/.checkpoint/rows.jsonl`，
  把进度写 `state.json`；重启时 `load_or_new()` 读回，已完成的组合直接跳过，
  被 503 打断的组合从 `start_page` 续抓。组合键用 `category|breed|prov` 而不是列表下标——
  下标会随 `--provinces`/`--breeds` 变化而漂移，把 A 组合的进度安到 B 组合头上
- `src/main.py`: 编排入口。`expand_combos()` 展开「品类 × 品种 × 省份」组合（默认 632 个：
  苹果 31×8 + 土豆 48×8）；`run_once()` 按请求预算分轮次采集（每轮打满 `REQUEST_BUDGET`
  就冷却 `RATE_LIMIT_BACKOFF` 秒再开下一轮），**每个组合的进度与行都经 `RunCheckpoint` 落盘**，
  整轮入库成功后 `purge()` 清掉断点；
  `_top_city_per_category()` 每个品类各取前 15 个城市——直接 `head(15)` 会让样本多的品类
  占满整张表，另一品类一个城市都不剩；
  `--offline` 从 `market_quote` 读回数据重出图，采集口径（clean_report/combos/rounds）
  继承上次真实采集，不伪造；唯一装配日志的地方
- `src/scheduler.py`: 调度层，**薄适配层**。只定义作业体 `run_once_job()`、作业名前缀
  `market` 与日志组件名；触发方式、`misfire_grace_time`（读 `config.MISFIRE_GRACE_SEC`，
  **7200 秒**，因为单轮实测 47~70 分钟）、启动时打印下次触发时间全部由
  `common/scheduler_base.py` 装配。`--once` 立即跑一次
- `src/report.py`: 报告层。读 `result.json` 生成 `output/report.md`，每个数字能指回 JSON 字段，
  不重新计算。省份/品种/价格区间三节都按品类分块；第三节末尾另有一张**同省份跨品类对比**表，
  数据取自 `by_cat_prov`，只列两品类都有样本的省份（单边省份画不出对比）。
  再往后是**同品种跨省对比**小节（取自 `by_breed_prov`，逐品种列各省均价与价差倍数，
  这是官方「各省份同品种均价」要求的落点；旧 result.json 无此字段时整段跳过），
  与**按品种划分的价格区间分布**（取自 `price_bins_by_breed`，每品种取主流/次主流档）。
  对比基线用 coverage 无阈值口径，不用过滤后的榜单 len。`_cmp()` 对缺字段（new=None）
  留空不编造，避免旧 result.json 触发崩溃
- `data/market.db`: SQLite 库
- `logs/`: 按天切分的日志文件
- `tests/test_clean.py`: 清洗层、存储层与多品类聚合的回归测试，54 条断言（用临时库，不碰生产数据）
- `tests/test_checkpoint.py`: 断点层回归测试，43 条断言（重定向 `CKPT_DIR` 到临时目录；
  含增量入库游标 commit / 跨进程重启 / ingests 异常游标不动 / 状态与行不同步夹游标 / purge 清游标）
- `tests/test_incremental_commit.py`: 端到端验证「崩溃时已完成组合已在库里」，8 条断言
- `tests/test_stale.py`: 陈旧检测基准回归，14 条断言（库内 fetched_at 老、result.json generated_at 新时
  必须判 stale=True，防止离线重放洗掉陈旧状态）
- `tests/test_breed_prov.py`: 同品种跨省口径回归，23 条断言（by_breed_prov 跨省过滤、
  product=category 排除、HAVING 别名可用、品种级分箱、报告数字指回 result.json、
  旧 result.json 兼容）
- `output/`: 十张 HTML 图（prov_bar/price_box/city_top/product_bar/dist_table/dist_pie/
  category_bar/cat_prov_bar/`breed_prov_bar` + `price_trend.html`，后者单日降级为空串）
  + `report.md` + `result.json` + `assets/echarts.min.js`

## 断点续抓：40 分钟的任务不能"全丢重来"

`run_once()` 原先把所有行攒在局部变量 `all_rows` 里，**跑完才一次性入库**。
632 个组合、每轮 9 个请求 + 600 秒冷却，实测一轮 40~70 分钟。进程在这个窗口里被杀、
机器休眠、Ctrl-C——已经抓到的几百行全部蒸发，下次从第 1 个组合重来。

`RunCheckpoint` 修的是这件事，三个设计决定：

1. **行落盘，进度也落盘，且行先于状态安全**。`rows.jsonl` 逐条追加并 `flush()`；
   `append_rows()` 在写行之前先确认 `state.json` 存在——
   否则「行文件有、状态文件无」会被 `load_or_new()` 判成全新断点并清空 `rows.jsonl`，
   已抓的行全丢。这个顺序是测试逼出来的，不是想出来的。
2. **组合键是 `category|breed|prov`，不是列表下标**。下标随 `--provinces`/`--breeds`
   变化而漂移，会把 A 组合的「已完成」安到 B 组合头上。
3. **按采集日分区，跨日不复用**。`load_or_new(day)` 发现 `state["day"] != day` 就整目录清掉。
   昨天的半截数据今天不该续——行情已经变了。

其他行为：
- `state.json` 损坏 → 当作全新断点，不崩
- `rows.jsonl` 最后一行被截断 → 逐行解析，坏行跳过，好行保留
- 整轮入库成功后 `purge()`，`data/.checkpoint/` 只在该存在的时候存在
- 恢复时打一行 `restored_summary()`：已完成几个组合、已存几行、从第几轮继续

## result.json 关键字段

| 字段 | 含义 | 检查什么 |
| --- | --- | --- |
| `offline_ready` | 图表能否在无网机器上打开 | `false` 说明找不到 echarts.min.js，会白屏 |
| `stale` | 上次结果距今是否超过 30 小时 | `true` 说明调度可能已停 |
| `price_trend` | 各采集日的均价 | 只有 1 条说明历史表刚建，需再跑一天 |
| `combo_summary` | 本轮组合的停止原因分布 | `combos_rate_limited` 高说明配额吃紧；`combos_no_data` 是平台确认无行情，不是抓取失败 |
| `combos` | 每个组合的 `got`/`declared`/`stop_reason` | `stop_reason=no_data` 表示平台声明总数就是 0（最近一轮 48 个组合里 23 个），不是抓取失败 |
| `coverage` | 全库无阈值 distinct 覆盖数（省份/城市/品种） | 与 `report.md` 基线对比用这一口径，不用榜单 len。当前 24 省 / 107 市 / 51 品种 |
| `price_bins` | **按品类分块**的价格区间分布（分布表与饼图共用） | 每块的占比合计 100%，改桶边界只改 `analyze.price_bins` |
| `price_bins_by_breed` | **按品种分块**的价格区间分布（键为「品类/品种」） | 样本≥`PRODUCT_MIN_N` 的品种才列入；报告第六节取主流/次主流档 |
| `by_category` / `by_cat_prov` | 品类均价、品类 × 省份均价 | `by_cat_prov` 只含两品类都有样本的省份 |
| `by_breed_prov` | **同品种跨省**均价（每行 = 品类+品种+省） | 只含同品种跨 ≥2 省、每省≥`PROV_MIN_N` 条的品种；报告「同品种跨省对比」与 `breed_prov_bar.html` 的数据源 |
| `db_total_rows` | `market_quote` 总行数 | 当前 768（随采集增长，读 result.json 实时值） |
| `charts` | 各图路径（10 张） | 空串说明该图数据不足被跳过 |

## 快照表回答不了"这周涨了吗"

`market_quote` 主键是 `(category, trade_date, product, place)`，同一行情的再次采集走 UPDATE，
旧报价永久丢失。因此：
- **要回答"这周苹果涨了吗"，必须读 `market_quote_history`**（主键含 `fetched_date`，只追加）
- `trade_date` 是**平台标的行情日**，`fetched_date` 是**我们的采集日**。两者可能不同
  （周末平台不更新行情）。走势按 `fetched_date` 分组才有意义——它回答的是
  "我们每天看到的价格怎么变"，不是"平台标的哪天的行情"
- 同一天内多次采集只保留最后一次（`ON CONFLICT DO UPDATE`）
- 走势图只统计能拆出省份的报价：产地拆不出省的连"哪里的价格"都说不清，混进均值只会失真
- 历史表是 2026-12-17 才加的，此前采集的数据不在里面，因此首次跑必然是单点、
  走势图返回空串。**这是正常状态，不是错误**

## 关键事实（全部实测）

- **列表页是 Nuxt 服务端渲染，没有独立 JSON 端点**：实测 `.probe/*.html` 是 `<html data-n-head-ssr>`，
  报价直接落在 HTML 的 `li.market-list-item` 里。实施方案「核心技术参考」写的是
  「Requests 构造参数请求 JSON 接口」，但本站没有独立 JSON 端点——本课题用
  `requests.get` 构造「品类/品种/省份/页码」URL 参数取页面、BeautifulSoup 解析 DOM，
  并在 `report.md` 第八节如实写明这个差异，不编造接口
- **分页路径**：`/hangqing/cdlist-<品类ID>-<品种ID>-<省ID>-0-0-<页>/`。**品种 ID 在第 2 段**（紧跟品类），
  不是第 3 段；品种ID=0 为不限品种，省ID=0 为全国不限。例：`cdlist-2001636-1035-0-15-0-1/` = 苹果/红富士/山东
- **每个品种组合有独立的 5 页免费额度**：遍历多个品种能拿到远超单一口径的样本，且不碰登录墙
- **未登录只可见前 5 页**：第 6 页起 `li.market-list-item` 为 0，且登录弹窗从 `display:none` 变为可见。
  这是**登录墙**，不是"平台没有更多数据"，也不是抓取失败。判定必须「列表 0 条 + 弹窗可见 + 文案含"继续浏览，请登录"」三条同时成立，
  只查节点存在会把正常页误判成墙（正常页也带同一个 `m-dialog`，只是隐藏着）。
  实测证据：`.probe/wall_p1.html` 15 条 + 弹窗隐藏；`.probe/wall_p6.html` 0 条 + 弹窗可见
- **503 是滑动窗口内的请求配额，不是永久封禁，也不是瞬时速率限制**：实测（`.probe/probe_quota.py`）
  冷却 620s 后、10s 间隔连打 10 个全 200，第 11 个 503；冷启动第一个请求查任意品种都 200 ——
  说明 503 与品种无关，是出口 IP 的计数。冷却 150s 后首请求仍 503，600s 可完全恢复。
  因此 `PAGE_INTERVAL_SEC = 10.0` 只是消耗配额的快慢，真正决定成败的是
  「一次窗口内打几个」+「冷却多久」。`REQUEST_BUDGET = 9` 是主动留余量的自限，
  `RATE_LIMIT_BACKOFF = 600` 是实测的恢复时长。命中后**整轮停下**不重试——
  旧实现 `sleep(45)` 后 `raise_for_status` 触发 tenacity 再试 3 次，每次都撞 503，把封禁拖得更长
- **组合展开是扩大样本的合法手段**：每个「品类 × 品种 × 省份」组合有独立的 5 页额度与独立声明总数。
  默认展开 632 个组合（苹果 31 品种 × 8 省份 = 248，土豆 48 品种 × 8 省份 = 384），
  样本量远超单一口径的 5 页 = 75 条。这不是绕过限制——第 6 页的登录墙对每个组合照样存在
- **品类 ID 必须实测**：`101034` 曾是「砂糖橘」的误标，实际是苹果品种「秦脆」的 ID，
  用它请求 `cdlist-101034-...` 直接 302 到 `/404/`。砂糖橘的真实 slug `/hangqing/shatangju/`
  已下线。**新增品类时先 curl 一次筛选 href，看返回的是不是行情页**，不要凭印象填 ID
- **品类必须贯穿聚合**：库里两个品类后，`by_prov` 若不带 `category` 分组，
  「最低省份」永远是土豆主产区（实测旧查询给出「内蒙古 1.00 元/公斤」，而内蒙古库里 19 条全是土豆）。
  这不是地域差异，是品类差异。`by_prov`/`by_product`/`by_city`/`price_bins` 全部按品类分开
- **`product == category` 的行不是品种**：那是「全国口径不筛品种」时抓到的报价，卖家没标品种，
  页面 `product` 显示的仍是品类名。把它当品种排进品种榜，它的均价其实是全部品种的混合值，
  既不是品种均价，又把其他品种的位次挤乱。聚合时 `WHERE product <> category`
- **城市榜必须按品类各取各的**：`by_city` 带品类列后，直接 `head(15)` 等于只留排在前面的品类
  （实测 15 行全是苹果，土豆的城市一个不剩），而表头写的是「高价城市 TOP」
- **单位**：页面是「元/斤」，需 ×2 换算「元/公斤」。`JIN_TO_KG = 2.0`
- **产地串无分隔**：「云南昭通市」是省名+市名连写，贪婪正则会把整串当省名。
  必须拿 `config.PROVINCES` 做前缀匹配，不能用正则猜
- `p2.html` 这种路径返回 301，无效；只有 cdlist 路径的页码递增有效
- **`crawl()` 返回 dict 不是 list**：`{rows, declared_total, stop_reason, pages}`。
  调用方必须取 `res["rows"]`——直接 `extend(res)` 会把字典的键当成数据写进库

## 运行

```bash
cd src && ../../.venv/Scripts/python.exe main.py                    # 默认：632 组合（苹果 248 + 土豆 384）
cd src && ../../.venv/Scripts/python.exe main.py --categories 苹果   # 只跑苹果（248 组合）
cd src && ../../.venv/Scripts/python.exe main.py --dry-run          # 只打印组合清单，不联网
cd src && ../../.venv/Scripts/python.exe main.py --categories 苹果 --provinces 全国   # 只跑全国口径
cd src && ../../.venv/Scripts/python.exe main.py --breeds 红富士,嘎啦 --provinces 全国,山东 --pages 2
```

参数：`--categories` 逗号分隔的品类名（默认全部：苹果,土豆）；`--provinces` / `--breeds`
逗号分隔（`--breeds` 仅在单品类时生效）；`--pages` 每组合页数上限（默认 5）；
`--budget` 每轮请求预算（默认 9）；`--cooldown` 预算用尽后的冷却秒数（默认 600）；
`--offline` 不联网，从库里读回已采集数据重出图（改图、调参时用它，不要为一张图重新消耗配额）。

```bash
cd src && ../../.venv/Scripts/python.exe main.py --offline          # 只重出图，不联网
cd src && ../../.venv/Scripts/python.exe scheduler.py               # 常驻调度（每日 10:00）
cd src && ../../.venv/Scripts/python.exe scheduler.py --once        # 立即跑一次（会真的联网采集）
cd .. && ../.venv/Scripts/python.exe tests/test_clean.py            # 清洗与历史表测试
cd .. && ../.venv/Scripts/python.exe tests/test_checkpoint.py       # 断点层测试
```

> `scheduler.py --once` 与 `main.py` 一样**会真实联网采集**，不是空跑验证。
> 只想验证调度链路是否连通，用桩替换 `main.run_once` 再调 `scheduler.run_once_job()`。

[PROTOCOL]: 更新本头后同步检查 ../CLAUDE.md

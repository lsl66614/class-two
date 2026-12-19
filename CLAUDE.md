# crawler-course —— 数据采集课程设计三课题

河南农业大学软件学院《数据采集》课程设计（2026-12-15 ~ 12-26）的三个课题实现。
三个课题共用一套分层范式，各自独立可跑。**三个课题均已跑通并出图**。

## 技术栈

Python 3.12 + requests + BeautifulSoup4 + pandas + SQLAlchemy + pyecharts + APScheduler + Playwright

## 目录

- `topic1_weather/` —— 课题一 城市天气与出行建议系统（基础）
- `topic2_market/` —— 课题二 农产品市场价格采集与地域差异分析（基础）
- `topic3_jd/` —— 课题三 电商平台商品比价与监控（进阶）
- `common/` —— 三课题共用模块（图表离线化、日志装配、调度器装配）
- `common/assets/echarts.min.js` —— 共享的离线图表依赖，三个课题都从这里取
- `.venv/` —— 共享虚拟环境（uv 创建，Python 3.12.12，**无 pip**，用 `uv pip` 管理）
- `.probe/` —— 探测阶段抓到的原始页面，仅用于复核，不参与运行
- `requirements.txt` —— 直接依赖清单（版本下限，从 .venv 实测导出）
- `README.md` —— 面向使用者的说明：三个课题各是什么、怎么装、怎么跑、产出在哪

## common/ 共享模块

- `common/chart_export.py`：
  - `render_offline(chart, out_dir, name)` —— 渲染 pyecharts 图表后，把 HTML 里的 echarts CDN
    引用换成本地 `assets/echarts.min.js`，并从候选路径拷一份 1.1 MB 的 echarts 6.0.0 过去；
    顺手把浏览器标签页标题从 pyecharts 的默认值换成图自己的标题（见「图表必须离线可开」）
  - `chart_page_title(chart, fallback="")` —— 从 `chart.options["title"]` 取标签页标题。
    注意该值是 **TitleOpts 对象**不是 dict（序列化发生在渲染时），要先摸 `.opts`，
    而 `.opts` 是 `list[dict]`；`<` `>` `&` 做 HTML 转义，超 40 字符截断
  - `offline_status(out_dir)` —— 报告该课题 output 是否真的能离线打开，供 `main.py` 写进 `result.json`
  - `portable(path)` —— 把绝对路径折成「相对项目根」形式，**仅供写进 `result.json` 用**。
    交付包会发到别的机器上，`D:\crawler-course\...` 到那边指不到任何东西；
    折成 `topic1_weather/output/temp_trend.html` 后从项目根出发就能找到。
    **不要用它代替真实路径去读写文件**：折出来的是相对项目根，而进程 cwd 是各课题的 `src/`。
    `render_offline` 与 `offline_status` 仍返回绝对路径，三个 `main.py` 在写盘那一刻才折
  - 候选路径顺序：**项目内优先**（`common/assets/` → `assets/` → 各课题 `output/assets/`），
    最后才退回开发机残留的 `D:\` 绝对路径。原先只有三个 `D:\` 路径，换机器全部失效，
    而失效是静默的——HTML 仍写 `assets/echarts.min.js`，打开却是白屏

  三个课题的 `analyze._write()` 全部改为调用它，**不要各写一份**。
  这是 `DRY` 的具体体现：离线化逻辑改一次，三处同时生效。

- `common/log_setup.py`：
  - `setup(component, log_path, level)` —— 装配根 logger 的终端 handler 与
    `TimedRotatingFileHandler`（按天切分，`encoding="utf-8"`，保留 30 天），返回具名 logger

  各课题的 `src/logger.py` 是薄适配层，只决定自己的日志文件名与组件名，**不重复实现 handler 装配**。
  `encoding` 必须显式指定：Windows 默认 GBK，中文日志会写成乱码或直接抛 `UnicodeEncodeError`。

- `common/scheduler_base.py`：
  - `build_scheduler(config, job, name, log, args, blocking)` —— 按 `config.SCHEDULE_MODE`
    装配 Cron 或 Interval 触发，统一 `misfire_grace_time=config.MISFIRE_GRACE_SEC` 与
    `coalesce=True`；作业 id 是 `{name}_daily` / `{name}_interval`
  - `run_forever(sched, log, on_start)` —— 注册 `EVENT_SCHEDULER_STARTED` 监听器打印
    下次触发时间，`start()` 阻塞，Ctrl-C 优雅退出；`on_start` 供各课题打自己的启动信息
  - `quiet_apscheduler()` / `stamp()` —— 压 APScheduler 自身日志、统一时间戳格式

  三个课题的 `src/scheduler.py` 是薄适配层，只决定「作业体是什么、作业叫什么、日志组件叫什么」。
  抽出来的理由是三个文件原先除作业体外逐行相同（各约 60 行），改一处要同步三处，
  而漏改的那个不会报错，只会在某天少跑一次。触发时刻与宽限时长仍由各课题的 `config.py` 决定。

  `common/tests/test_scheduler_base.py`（37 条断言）锁住三个课题的触发时刻、宽限时长、
  作业 id 与位置参数透传——这三项按课题特性逐个定，写错不会报错。

## 图表必须离线可开（交付硬要求）

课程汇报要在别的机器上演示，报告也要拷给别人。pyecharts 默认从
`assets.pyecharts.org` 拉 echarts.js，**那台机器没网就是白屏**——不是图坏了，
是依赖没下载下来。

三课题现状：`output/*.html` 全部引用 `assets/echarts.min.js`，双击即可打开。
新增图表时必须走 `common.chart_export.render_offline`，不要直接调 `chart.render()`。

**标签页标题也归它管**：pyecharts 一律把 `<title>` 写成 `Awesome-pyecharts`，
交付时一个目录十几张图、浏览器标签页全叫这个名字，认不出谁是谁。
`render_offline` 渲染后把标题换成图自己 `TitleOpts(title=...)` 的文字，
没有 title 组件的用文件名兜底。**只替换默认值**：调用方显式传过
`InitOpts(page_title=...)` 时不动它。副标题（`subtext`）不进标签页——
它是图内的口径说明，实测长的有 40 字，拼进去会被截成「…覆盖」这种半句话。

**离线化状态要能检查**：三个课题的 `result.json` 都有 `offline_ready` 字段。
它为 `false` 时控制台会打印「离线化失败，HTML 将依赖 CDN」并给出修复路径。
不要只靠"看一眼 assets 目录有没有文件"来判断——js 在但 HTML 没替换成功同样是白屏。

## 配置

- `dsn` —— 每个课题的 `src/config.py` 里一行。默认 SQLite，换 MySQL 只改该行
- 无任何硬编码凭据；不读环境变量以外的密钥

## 运行

```bash
# 课题一
cd topic1_weather/src && ../../.venv/Scripts/python.exe main.py
# 课题一离线重跑（从 forecast_daily 读回，不联网）
cd topic1_weather/src && ../../.venv/Scripts/python.exe main.py --offline
# 课题一报告（读 result.json 写 output/report.md，不联网）
cd topic1_weather/src && ../../.venv/Scripts/python.exe report.py
# 课题一演示数据（回填跨天预报供漂移图演示；--purge 清除）
cd topic1_weather/src && ../../.venv/Scripts/python.exe seed_drift_demo.py --days 2
cd topic1_weather/src && ../../.venv/Scripts/python.exe seed_drift_demo.py --purge
# 课题一定时调度 / 只跑一次
cd topic1_weather/src && ../../.venv/Scripts/python.exe scheduler.py
cd topic1_weather/src && ../../.venv/Scripts/python.exe scheduler.py --once

# 课题二
cd topic2_market/src && ../../.venv/Scripts/python.exe main.py
# 课题二离线重跑（从 market_quote 读回，不联网）
cd topic2_market/src && ../../.venv/Scripts/python.exe main.py --offline
# 课题二报告（读 result.json 写 output/report.md，不联网）
cd topic2_market/src && ../../.venv/Scripts/python.exe report.py
# 课题二定时调度 / 只跑一次
cd topic2_market/src && ../../.venv/Scripts/python.exe scheduler.py
cd topic2_market/src && ../../.venv/Scripts/python.exe scheduler.py --once

# 课题三（需先登录京东）
cd topic3_jd/src && ../../.venv/Scripts/python.exe main.py
# 课题三离线重跑（用 data/raw.jsonl，不联网）
cd topic3_jd/src && ../../.venv/Scripts/python.exe main.py --offline

# 测试（纯 assert，无 pytest 依赖）
cd topic1_weather && ../.venv/Scripts/python.exe tests/test_advice.py
cd topic1_weather && ../.venv/Scripts/python.exe tests/test_alarm.py
cd topic1_weather && ../.venv/Scripts/python.exe tests/test_drift.py
cd topic1_weather && ../.venv/Scripts/python.exe tests/test_db.py
cd topic1_weather && ../.venv/Scripts/python.exe tests/test_fetcher.py
cd topic1_weather && ../.venv/Scripts/python.exe tests/test_seed.py
cd topic1_weather && ../.venv/Scripts/python.exe tests/test_offline.py
cd topic1_weather && ../.venv/Scripts/python.exe tests/test_report.py
cd topic2_market && ../.venv/Scripts/python.exe tests/test_clean.py
cd topic2_market && ../.venv/Scripts/python.exe tests/test_checkpoint.py
cd topic3_jd && ../.venv/Scripts/python.exe tests/test_clean.py
cd topic3_jd && ../.venv/Scripts/python.exe tests/test_health.py
.venv/Scripts/python.exe common/tests/test_scheduler_base.py
.venv/Scripts/python.exe common/tests/test_chart_export.py
```

## 三个课题的数据源事实（均为实测，详见各 L2）

| 课题 | 可用端点 | 已失效端点 | 限速 |
| --- | --- | --- | --- |
| 一 天气 | `weather.cma.cn/api/weather/view`、`/api/now/{station}`（含 `alarm` 官方预警数组） | `www.nmc.cn/rest/weather`、`weather.com.cn/data/cityinfo` | 3 秒 |
| 二 农产品 | `cnhnb.com/hangqing/cdlist-<品类>-<品种>-<省>-0-0-<页>/`，**未登录每组合前 5 页，第 6 页登录墙；已登录可翻到末页** | `p2.html`（301） | 10 秒 + 每轮 9 请求 |
| 三 京东 | 搜索页 `div[data-sku]`，**必须登录态**；翻页靠点分页控件，URL `page` 参数不驱动 SPA | `li.gl-item`（旧版） | 8 秒 |

**课题一的官方预警必须用起来**：`/api/now/{station}` 返回的 `alarm` 数组是气象台已发布的
预警（实测抓到过「暴雪蓝色」「道路结冰黄色」）。只存不用等于白抓——规则层自己算的是
"按阈值该注意什么"，官方预警是"已经发布了什么"，两者并列才有说服力。
两者可能打架（实测 12-17 官方发暴雪、7 天预报里却一条降水都没有），
此时 `alarms.conflict=true`，报告置顶提示以官方为准，不静默丢弃。

## 课题二的采样策略：组合展开而非翻更多页

惠农网对**每个筛选组合**单独给 5 页免登录额度，第 6 页起是登录墙。采集器不带 Cookie，
因此扩大样本的现行做法是遍历「品类 × 品种 × 省份」组合，不是想办法翻第 6 页：

- URL 第 2 段是**品种 ID**，第 3 段是省份 ID：`cdlist-2001636-1035-0-15-0-1/` = 苹果/红富士/山东
- 默认展开 **632 个组合**：苹果 31 品种 × 8 省份 = 248，土豆 48 品种 × 8 省份 = 384
- **登录态能突破第 6 页**（2026-12-18 ego 浏览器已登录实测：红富士/全国 第 6/7/9 页分别返回
  15/15/3 条、弹窗保持隐藏，共 123 条 9 页全可见；同日未登录复验同一 URL 仍 0 条 + 弹窗可见。
  12-17 的「登录态不能突破」结论已推翻）。**采集器目前不带 Cookie**，仍按「未登录 5 页 + 组合展开」跑；
  要不要用 Cookie 放大页数未定
- 503 是滑动窗口配额：约 10 个请求/窗口，冷却 600 秒恢复。采集必须按轮次跑，
  被打断的组合记断点续抓，不从头重来
- **多品类后聚合必须带品类分组**：苹果 6 元/公斤、土豆 1 元/公斤，混算会把"最低省份"
  判成土豆产区。`by_prov`/`by_product`/`by_city`/`price_bins` 全部按品类分开，
  单品类图只画样本最多的那个；`by_cat_prov` 只保留**两品类都有样本**的省份（单边省份画不出对比），
  且每省每品类 ≥ `CAT_PROV_MIN_N`（5）条，与 `by_prov` 同门槛
- **`product == category` 的行不是品种**：那是「全国口径不筛品种」时抓到的报价，卖家没标品种，
  页面 `product` 显示的就是品类名。把它当成叫「苹果」的品种排进品种榜，它的均价其实是
  全部品种的混合值，既不是品种均价，又把其他品种的位次挤乱。聚合时 `WHERE product <> category`
- **带品类维度的榜单不能直接 `head(N)`**：`by_city` 按品类分组后，`head(15)` 只会留下排在前面的
  品类（实测 15 行全是苹果）。多品类榜单一律按品类各取各的前 N，再拼接
- **官方要的「同品种跨省均价」必须固定品种再比省**：`by_prov` 按品类分省仍混着品种，
  一个省贵可能是主产秦脆，不是产地溢价。`by_breed_prov` 按 `(品类,品种,省)` 分组，
  每省≥`PROV_MIN_N` 条、只留同品种跨≥2省的品种，才是剥离品种结构后的真地域差异。
  报告「同品种跨省对比」与 `breed_prov_bar.html` 都读它。
  实测红富士跨 9 省、价差 2.99 倍（四川 8.58 / 辽宁 2.87），黄心土豆跨 7 省 1.76 倍。
  价格区间也要按品种切箱（`price_bins_by_breed`），品类切箱只回答「苹果贵还是土豆贵」

## 快照与历史（三课题统一范式）

三课题都有"当前值"语义的表，但只存当前值回答不了"变了没有"：

| 课题 | 快照表（覆盖写） | 历史表（只追加，主键含 `fetched_date`） | 历史表回答的问题 |
| --- | --- | --- | --- |
| 课题一 | `forecast_daily` | `forecast_history` | 预报改口了吗（漂移/准确率） |
| 课题二 | `market_quote` | `market_quote_history` | 这周苹果涨了吗 |
| 课题三 | `jd_item` | `jd_price_history` | 这款降价了吗 |

课题一的原始缺口：7 天预报写进 `forecast_daily`，主键 `(station_id, forecast_date)`，
同一目标日被再次预报时走 UPDATE，**旧记录永久丢失**。后果是"预报准不准"这件事
在自己的库里算不出来：没有历史版本，就没有漂移，也没有准确率。课题二、三是同一个病。

**铁律：不要改现有快照表的主键。** 那会破坏幂等写入（同一数据被反复插入），
历史需求一律用新增的追加表满足。

历史表的三条共性设计：
- 主键含 `fetched_date`。**课题一是采集时次（`YYYY-MM-DD HH:MM`），课题二三是采集日**。
  这个差异是实测倒逼出来的：课题一每天 07:00 与 19:00 各采一次，若 `fetched_date` 只到日，
  两次采集共用主键、后一次 UPDATE 掉前一次——实测把 12-17 02:52 那次采集整个覆盖了，
  漂移分析永远凑不齐两个版本。课题二三是长周期行情（周级变化），日粒度足够，
  且日内重复采集本来就是噪声，不需要区分
- 原始秒级时间另存 `fetched_at` 列，需要时仍可回溯
- **两个门槛分开判**（课题一）：`fetch_days`（采集**日**数）决定够不够做漂移分析——
  同一天内多次采集是日内抖动，不是"隔天改口"；`fetch_slots`（采集**时次**数）只决定图上有几条线。
  只有 1 个采集日时，走势图返回空串并在 `result.json` 里写明原因。
  **这是正常状态，不是错误**——首次部署、刚清库都会看到它

## 交付物共性约定

- 图表**不依赖外网**：三课题的 HTML 全部引用本地 `assets/echarts.min.js`，双击即可打开。
  新增图表必须走 `common.chart_export.render_offline`，不要直接 `chart.render()`
- 原始数据落 `data/`，图表与 `result.json` 落 `output/`
- 每个课题的 L2 记录「实测发现的数据陷阱」，不要只写功能
- **离线重跑能力**：三课题都支持，`--offline` 语义一致。
  - 课题一：`main.py --offline` 从 `forecast_daily` 读回已采集预报重出图；
    不写库、不伪造采集统计，`result.json` 标 `offline_replay=true` 与继承来源
  - 课题二：`main.py --offline` 从 `market_quote` 读回已采集数据重出图
  - 课题三：`main.py --offline` 读 `data/raw.jsonl`

  不要为改一张图去重新抓一遍数据源（会被限速，也浪费对方资源）。
- **报告层**：课题一、课题二都有 `report.py`，只读 `result.json` 写 `output/report.md`，
  不重算任何数字——每个数字都要能指回 `result.json` 的字段。缺字段时留空，不编造。
  课题一的报告把**官方预警置顶**：气象台已发布的东西比自算评分更权威；
  预警与预报口径打架时（`alarms.conflict=true`）显式提示以官方为准
- **调度**：三课题都有 `scheduler.py`，`--once` 立即跑一次。
  注意 `--once` 会**真实联网采集**，不是空跑；只想验证调度链路就用桩替换 `run_once`。
  装配逻辑（触发方式二选一、misfire 宽限、启动打印下次触发时间）统一在
  `common/scheduler_base.py`，三个 `scheduler.py` 只是薄适配层，只写自己的作业体。
  三个参数必须跟着任务特性走，不能照抄：`STALE_HOURS`（课题一）由调度周期 × 1.5 推导，
  写死数字会和 cron 间隔撞成边界误判；`MISFIRE_GRACE_SEC` 按单轮实测耗时定
  （课题一 600 / 课题二 7200 / 课题三 1800）；打印下次触发时间只能在
  `EVENT_SCHEDULER_STARTED` 监听器里做，`start()` 之前读 `next_run_time` 会抛
  `AttributeError`（`Job` 用 `__slots__`）
- **日志**：三个课题统一走 `logging`，同时输出终端与各自 `logs/<topic>.log`
  （课题一 `weather.log`、课题二 `market.log`、课题三 `jd.log`）。
  文件名固定、由 handler 按天滚动成 `<base>.2026-12-17`，**不是每天新建一个日期名文件**。
  业务层一律 `logging.getLogger(__name__)`，不直接 `print`；逐页/逐条明细用 `debug`，
  阶段与结论用 `info`
- **演示数据必须可识别**：课题一的 `seed_drift_demo.py` 回填跨天预报时，每行都写
  `source='demo'`，与真实采集的 `'live'` 在库里区分，`--purge` 一键清回。
  课程设计只有两三天，跨天漂移图默认永远出不来——但**演示数据不能冒充真实采集**，
  报告与答辩里用到就必须声明
- **测试**：三课题都有 `tests/test_*.py`，纯 assert 脚本、无 pytest 依赖，用临时库隔离不碰生产数据。
  课题一 248 条（规则 37 + 预警 43 + 漂移 40 + 存储 19 + 采集 12 + 种子 19 + 离线 23 + 报告 38
  + 对抗性 17：字段缺失不崩、日期全剔报警、越界置空、插值、report 告警渲染），
  课题二 267 条（清洗 58：清洗 + 历史表 + 多品类聚合 + 三处聚合修正 + by_cat_prov 下限
  + province_filter 更新；断点 47：跨日分区、组合键、续抓页码、purge + 增量入库游标
  commit / 跨进程重启 / 异常游标不动 + state.json 原子写；端到端增量入库 8；
  陈旧检测 14；同品种跨省口径 23：by_breed_prov 跨省过滤、product=category 排除、
  品种级分箱、报告数字指回 result.json；走势分品类 18：按采集日×品类分组、均价不混算、
  图两条线、单日降级、旧 result.json 兼容；采集层健壮性 37：network_error 封顶、
  http_error、structure_changed、429 → RateLimited、resume 带 got、续抓 already_got 判 reached_total；
  品种级区间表 14：矩阵表结构、样本不足排除、混合报价排除、空数据退化、报告图注；
  对抗性 48：负号价格、直辖市产地、日期全剔报警（all_dates_bad）、stop_reason 映射边界、
  断点并发与损坏、报告告警端到端渲染），
  课题三 156 条（清洗 131：型号抽取 + 多型号剔除 + 中文型号白名单 + CPU 归一 +
  跨关键词归属 + 品牌渠道拆分 + 历史表当天作用域 + 跨日降价榜；健康状态 25：登录/风控拦截落盘、
  stale 判定区分「调度器死了」与「被登录态挡住」），
  `common/` 63 条（调度装配 37：三课题触发时刻/宽限/作业 id 不串味、interval 模式、
  位置参数透传、启动监听器与 `on_start` 回调、`hasattr` 的真实行为；
  图表输出 26：标签页标题取名与转义、显式 page_title 不被覆盖、无 title 组件用文件名兜底、
  离线化失败时保留 CDN 写法但标题照改、offline_status 仍能报出依赖、portable 折路径）。
  **合计 734 条**（逐套件实测）。
  改清洗规则、聚合口径或历史表写入后必须重跑对应课题的测试

## 分层约定（三个课题一致）

| 层 | 文件 | 职责 |
| --- | --- | --- |
| 配置 | `config.py` | 路径、URL、选择器、限速、阈值。唯一可改常量处 |
| 采集 | `fetcher.py` | 只负责把数据拿回来，不裁剪字段 |
| 清洗 | `clean.py` | 单位换算、异常剔除、字段拆分，产出规整表 |
| 存储 | `db.py` | DDL 与幂等写入。上层不写 SQL |
| 分析 | `advice.py` / `analyze.py` / `drift.py` | 规则与图表，只读数据 |
| 编排 | `main.py` | 按序串联各层，不含业务细节 |
| 断点 | `checkpoint.py` | 长任务的进度与已抓行落盘，重启跳过已完成部分（仅课题二） |
| 健康 | `health.py` | 「为什么没采到」落成独立文件，让 stale 判定分得清原因（仅课题三） |
| 调度 | `scheduler.py` | 只调 `run_once`，不含业务细节（三课题一致）。装配在 `common/scheduler_base.py`；各课题只决定作业体与作业名，触发时刻与 `MISFIRE_GRACE_SEC` 仍由自己的 `config.py` 定 |
| 日志 | `logger.py` | 终端 + 按天切分的文件，其余模块不直接 print（三课题一致） |
| 测试 | `tests/test_*.py` | 纯 assert 脚本，无 pytest 依赖（三课题一致） |

新增数据源时只改 `fetcher.py`，其余层不动。

## 代码约定（踩过的坑）

1. **不写 `x or 0` 处理可能缺失的数值**。`None or 0` 会把缺失变成真实的 0，
   造出假数据：低温 None 被当成 0℃ 命中"低温"规则，高温 None 与真实最低温相减
   造出"温差 10℃"。用显式 `is None` 判断，判不了就不判。
2. **规则表用 `cond(row, hit)` 签名**。`hit` 是已命中的标签集合，
   让后续规则能排除已被覆盖的情况，避免同一现象被扣两次分
   （冻雨曾同时命中"雨雪"与"降水"，实测造出 47 分的失真低分）。
3. **冷却逻辑放在重试内部**。tenacity 的重试间隔是 2/4/8 秒，
   冷却写在重试外层只能保护第一次尝试，第一次重试只等 2 秒，比设计的 3 秒还短。
4. **日志用 `logging` 不用 `print`**。`FileHandler` 必须显式 `encoding="utf-8"`，
   Windows 默认 GBK 会把中文写成乱码或直接抛 `UnicodeEncodeError`。
5. **测试用临时库**。`config.DSN` 在测试里指向 `tempfile.mkdtemp()`，
   `db._engine = None` 强制重建引擎。绝不写生产 `data/weather.db`。


# crawler-course —— 数据采集课程设计三课题

河南农业大学软件学院《数据采集》课程设计（2026-12-15 ~ 12-26）的三个课题实现。
三个课题共用一套分层范式，各自独立可跑。**三个课题均已跑通并出图**。

## 技术栈

Python 3.12 + requests + BeautifulSoup4 + pandas + SQLAlchemy + pyecharts + APScheduler + Playwright

## 目录

- `topic1_weather/` —— 课题一 城市天气与出行建议系统（基础）
- `topic2_market/` —— 课题二 农产品市场价格采集与地域差异分析（基础）
- `topic3_jd/` —— 课题三 电商平台商品比价与监控（进阶）
- `common/` —— 三课题共用模块（图表离线化、日志装配）
- `common/assets/echarts.min.js` —— 共享的离线图表依赖，三个课题都从这里取
- `.venv/` —— 共享虚拟环境（uv 创建，Python 3.12.12，**无 pip**，用 `uv pip` 管理）
- `.probe/` —— 探测阶段抓到的原始页面，仅用于复核，不参与运行
- `requirements.txt` —— 直接依赖清单（版本下限，从 .venv 实测导出）
- `README.md` —— 面向使用者的说明：三个课题各是什么、怎么装、怎么跑、产出在哪

## common/ 共享模块

- `common/chart_export.py`：
  - `render_offline(chart, out_dir, name)` —— 渲染 pyecharts 图表后，把 HTML 里的 echarts CDN
    引用换成本地 `assets/echarts.min.js`，并从候选路径拷一份 1.1 MB 的 echarts 6.0.0 过去
  - `offline_status(out_dir)` —— 报告该课题 output 是否真的能离线打开，供 `main.py` 写进 `result.json`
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

## 图表必须离线可开（交付硬要求）

课程汇报要在别的机器上演示，报告也要拷给别人。pyecharts 默认从
`assets.pyecharts.org` 拉 echarts.js，**那台机器没网就是白屏**——不是图坏了，
是依赖没下载下来。

三课题现状：`output/*.html` 全部引用 `assets/echarts.min.js`，双击即可打开。
新增图表时必须走 `common.chart_export.render_offline`，不要直接调 `chart.render()`。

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
cd topic1_weather && ../.venv/Scripts/python.exe tests/test_drift.py
cd topic2_market && ../.venv/Scripts/python.exe tests/test_clean.py
```

## 三个课题的数据源事实（均为实测，详见各 L2）

| 课题 | 可用端点 | 已失效端点 | 限速 |
| --- | --- | --- | --- |
| 一 天气 | `weather.cma.cn/api/weather/view`、`/api/now/{station}` | `www.nmc.cn/rest/weather`、`weather.com.cn/data/cityinfo` | 3 秒 |
| 二 农产品 | `cnhnb.com/hangqing/cdlist-<品类>-<品种>-<省>-0-0-<页>/`，**每组合前 5 页，第 6 页登录墙** | `p2.html`（301） | 10 秒 + 每轮 9 请求 |
| 三 京东 | 搜索页 `div[data-sku]`，**必须登录态** | `li.gl-item`（旧版） | 8 秒 |

## 课题二的采样策略：组合展开而非翻更多页

惠农网对**每个筛选组合**单独给 5 页免费额度，第 6 页起是登录墙。因此扩大样本的正确做法
是遍历「品种 × 省份」组合，不是想办法翻第 6 页：

- URL 第 2 段是**品种 ID**，第 3 段是省份 ID：`cdlist-2001636-1035-0-15-0-1/` = 苹果/红富士/山东
- 苹果有 31 个品种，31 品种 × 全国 = 31 个组合，每个组合最多 75 条，样本量远超单一口径
- 登录态**不能**突破第 6 页（实测：内置浏览器已登录，第 6 页照样弹墙），所以不必为采集去取 Cookie
- 503 是滑动窗口配额：约 10 个请求/窗口，冷却 600 秒恢复。采集必须按轮次跑，
  被打断的组合记断点续抓，不从头重来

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
- 主键含 `fetched_date`（精确到日），同一天内多次采集只留最后一次。
  日粒度分析不需要区分同日抖动，而精确到秒会让"隔天变化"的信号被同日噪声淹没
- 原始秒级时间另存 `fetched_at` 列，需要时仍可回溯
- 只有 1 个采集日时，走势图返回空串并在 `result.json` 里写明原因。
  **这是正常状态，不是错误**——首次部署、刚清库都会看到它

## 交付物共性约定

- 图表**不依赖外网**：三课题的 HTML 全部引用本地 `assets/echarts.min.js`，双击即可打开。
  新增图表必须走 `common.chart_export.render_offline`，不要直接 `chart.render()`
- 原始数据落 `data/`，图表与 `result.json` 落 `output/`
- 每个课题的 L2 记录「实测发现的数据陷阱」，不要只写功能
- **离线重跑能力**：三课题都支持。
  - 课题一：`main.py` 每次联网；只重出图就直接调 `analyze` 层
  - 课题二：`main.py --offline` 从 `market_quote` 读回已采集数据重出图
  - 课题三：`main.py --offline` 读 `data/raw.jsonl`

  不要为改一张图去重新抓一遍数据源（会被限速，也浪费对方资源）。
- **调度**：三课题都有 `scheduler.py`，`--once` 立即跑一次。
  注意 `--once` 会**真实联网采集**，不是空跑；只想验证调度链路就用桩替换 `run_once`。
- **日志**：三个课题统一走 `logging`，同时输出终端与各自 `logs/<topic>.log`
  （课题一 `weather.log`、课题二 `market.log`、课题三 `jd.log`）。
  文件名固定、由 handler 按天滚动成 `<base>.2026-12-17`，**不是每天新建一个日期名文件**。
  业务层一律 `logging.getLogger(__name__)`，不直接 `print`；逐页/逐条明细用 `debug`，
  阶段与结论用 `info`
- **测试**：三课题都有 `tests/test_*.py`，纯 assert 脚本、无 pytest 依赖，用临时库隔离不碰生产数据。
  课题一 52 条（规则 29 + 漂移 23），课题二 38 条（清洗 + 历史表），课题三 63 条（清洗 + 历史表）。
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
| 调度 | `scheduler.py` | 只调 `run_once`，不含业务细节（三课题一致） |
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


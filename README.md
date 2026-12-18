# crawler-course —— 数据采集课程设计三课题

河南农业大学软件学院《数据采集》课程设计（2026-12-15 ~ 12-26）的三个课题实现。
三个课题共用一套分层范式，各自独立可跑，**三课题均已跑通并出图**。

## 三个课题各是什么

| 课题 | 目录 | 干什么 | 数据源 | 难度 |
| --- | --- | --- | --- | --- |
| 一 城市天气与出行建议 | `topic1_weather/` | 抓郑州 7 天预报与实时观测，清洗入库，出气温趋势/天气分布/出行适宜度/预报漂移四张图，按规则给出逐日出行建议并并入官方预警 | 中国气象局 `weather.cma.cn` 的 JSON 接口 | 基础 |
| 二 农产品市场价格 | `topic2_market/` | 抓惠农网苹果行情，按品种 × 省份展开采样，按省份/城市/品种做地域价差分析 | `cnhnb.com` 行情列表页 | 基础 |
| 三 电商比价与监控 | `topic3_jd/` | 抓京东笔记本搜索结果（两个关键词 × 3 页），做价格—热度散点、品牌/型号/系列/关键词五维聚合 | 京东搜索页（React 渲染，需登录态） | 进阶 |

`common/` 是三课题共用的图表离线化、日志装配与调度器装配模块，`_deliver/` 是汇报材料生成脚本（可选）。

## 拿到压缩包后怎么开始

包内顶层只有一个 `crawler-course/` 目录，解压即得完整项目，不会散一地。**已带数据**：
三个 SQLite 库与课题三的 `data/raw.jsonl` 都在，所以装完依赖就能直接出图、看报告，不必先联网采集。

```bash
# 1) 建环境装依赖（Python 3.12；本项目在 3.12.12 上实测通过）
cd crawler-course
uv venv .venv --python 3.12
uv pip install -r requirements.txt --python .venv/Scripts/python.exe
.venv/Scripts/playwright.exe install chromium      # 仅课题三需要，只需装一次

# 2) 不联网先验一遍：三课题各出一遍图
cd topic1_weather/src && ../../.venv/Scripts/python.exe main.py --offline && ../../.venv/Scripts/python.exe report.py
cd ../../topic2_market/src && ../../.venv/Scripts/python.exe main.py --offline && ../../.venv/Scripts/python.exe report.py
cd ../../topic3_jd/src && ../../.venv/Scripts/python.exe main.py --offline

# 3) 跑测试（643 条断言，纯 assert，不需要 pytest）
cd ../.. && .venv/Scripts/python.exe topic1_weather/tests/test_advice.py
```

> 本项目原有的 `.venv` 是用 uv 创建的，里面**没有 pip**。所以重建后也要用
> `uv pip ... --python .venv/Scripts/python.exe`，不要用 `.venv/Scripts/python.exe -m pip`。
> 用 `python -m venv .venv` 建的普通环境则不受此限。

**包里没有的东西**（都不该有）：`.venv/`（248 MB，按上面的命令重建）、`.git/`、
`.jdprofile*/`（含京东登录 Cookie）、`.playwright-cli/`、`.probe/`（含真实 Cookie 与 token）、
`logs/`（运行日志，换机器无意义）。

**需要联网才有输出的部分**：课题一/二/三的联网采集（`main.py` 不带 `--offline`）、
课题三的浏览器采集（要先登录京东）、三个 `scheduler.py --once`。
课题一、二的跨天走势图与课题三的降价榜需要两个采集日，包里的库只有一天，
这几张图按设计降级为空——不是坏了。

## 怎么跑

```bash
# 课题一：天气与出行建议
cd topic1_weather/src && ../../.venv/Scripts/python.exe main.py

# 课题一：定时调度（默认每天 07:00 与 19:00）
cd topic1_weather/src && ../../.venv/Scripts/python.exe scheduler.py
# 只跑一次、不等定时点（验证调度链路用）
cd topic1_weather/src && ../../.venv/Scripts/python.exe scheduler.py --once

# 课题二：农产品价格
cd topic2_market/src && ../../.venv/Scripts/python.exe main.py
# 课题二离线重跑：从库里读回已采集的报价，不联网（调图用，别重抓）
cd topic2_market/src && ../../.venv/Scripts/python.exe main.py --offline
# 课题二报告：读 result.json 写 output/report.md（不联网）
cd topic2_market/src && ../../.venv/Scripts/python.exe report.py
# 课题二定时调度（默认每天 10:00）
cd topic2_market/src && ../../.venv/Scripts/python.exe scheduler.py

# 课题三：京东比价（需先登录京东）
cd topic3_jd/src && ../../.venv/Scripts/python.exe main.py
# 课题三离线重跑：读 data/raw.jsonl，不联网（调图用，别重抓）
cd topic3_jd/src && ../../.venv/Scripts/python.exe main.py --offline
# 课题三定时调度（默认每天 09:00）
cd topic3_jd/src && ../../.venv/Scripts/python.exe scheduler.py
```

> `scheduler.py --once` 会**真实联网采集一轮**，不是空跑。
> 只想验证调度链路（作业有没有被调用、异常会不会打断调度器）就用桩替换 `main.run_once`，别真发请求。

## 测试

十八个测试文件都是纯断言计数器，不依赖 pytest，直接跑：

```bash
.venv/Scripts/python.exe topic1_weather/tests/test_advice.py   # 37 条
.venv/Scripts/python.exe topic1_weather/tests/test_drift.py    # 40 条
.venv/Scripts/python.exe topic1_weather/tests/test_alarm.py    # 43 条
.venv/Scripts/python.exe topic1_weather/tests/test_db.py       # 19 条
.venv/Scripts/python.exe topic1_weather/tests/test_fetcher.py  # 12 条
.venv/Scripts/python.exe topic1_weather/tests/test_seed.py     # 19 条
.venv/Scripts/python.exe topic1_weather/tests/test_offline.py  # 23 条
.venv/Scripts/python.exe topic1_weather/tests/test_report.py   # 38 条
.venv/Scripts/python.exe topic2_market/tests/test_clean.py      # 58 条
.venv/Scripts/python.exe topic2_market/tests/test_checkpoint.py # 47 条
.venv/Scripts/python.exe topic2_market/tests/test_incremental_commit.py # 8 条
.venv/Scripts/python.exe topic2_market/tests/test_stale.py      # 14 条
.venv/Scripts/python.exe topic2_market/tests/test_breed_prov.py # 23 条
.venv/Scripts/python.exe topic2_market/tests/test_price_trend.py # 18 条
.venv/Scripts/python.exe topic2_market/tests/test_fetcher_resilience.py # 37 条
.venv/Scripts/python.exe topic2_market/tests/test_breed_dist.py   # 14 条
.venv/Scripts/python.exe topic3_jd/tests/test_clean.py          # 131 条
.venv/Scripts/python.exe topic3_jd/tests/test_health.py         # 25 条
.venv/Scripts/python.exe common/tests/test_scheduler_base.py    # 37 条
```

合计 643 条断言。业务测试都在 `tempfile.mkdtemp()` 里建临时库，不碰 `data/` 下的真实数据；
调度测试在内存里装配 `BackgroundScheduler`，不启动、不联网。

## 产出在哪

```
topic1_weather/output/    temp_trend.html / weather_pie.html / advice_bar.html / forecast_drift.html / result.json
topic1_weather/data/      weather.db（SQLite）
topic1_weather/logs/      weather.log（按天切分，保留 30 天）
topic2_market/output/     prov_bar.html / price_box.html / city_top.html / product_bar.html / dist_table.html / breed_dist_table.html / dist_pie.html / category_bar.html / cat_prov_bar.html / breed_prov_bar.html / price_trend.html / report.md / result.json
topic2_market/logs/       market.log
topic3_jd/output/         price_comment_scatter.html / brand_bar.html / ram_pie.html / value_top.html / model_bar.html / series_spread.html / keyword_bar.html / price_trend.html / price_change.html / result.json
topic3_jd/logs/           jd.log
```

- 所有 `output/*.html` **双击即可打开，不需要联网**：`common/chart_export.py` 把 pyecharts 默认的
  CDN 引用换成了本地 `assets/echarts.min.js`。
- `result.json` 里都有 `offline_ready` 字段。它为 `false` 就说明这台机器上找不到 echarts 源文件，
  图拷到无网机器会白屏——按控制台告警给出的路径补一份即可。
- 三课题的日志都是**固定文件名 + 按天切分**（`TimedRotatingFileHandler`，保留 30 天），
  不是每天新建一个日期名文件。handler 装配在 `common/log_setup.py`，各课题的 `src/logger.py` 只定文件名。
- `price_trend.html` 是价格走势图，需要**两天以上**的历史数据才出图；首次运行只有一天，
  该图不出、`result.json` 的 `price_trend` 为空，属正常降级，跑满两天后自动出现。
- `result.json` 里的 `stale` / `stale_info` 用于判断**上次结果是不是太旧**（课题一阈值 18 小时，
  由 07:00/19:00 的采集间隔 ×1.5 推导；课题二、三 30 小时）。它为 `true` 说明调度器可能已经停了，
  不是本次采集失败。
- `result.json` 里的图表路径是**相对项目根**的（如 `topic1_weather/output/temp_trend.html`），
  不是绝对路径——交付包换台机器也能顺着找。程序内部读写仍用绝对路径，只在落盘那一刻折。

## 换数据库

每个课题的 `src/config.py` 里有一行 `DSN`，默认 SQLite。换 MySQL 只改那一行：

```python
DSN = "mysql+pymysql://user:password@127.0.0.1:3306/crawler?charset=utf8mb4"
```

上层不写 SQL，`db.py` 的 DDL 是唯一需要跟着改的地方。

## 目录约定

```
crawler-course/
├── CLAUDE.md              项目地图（分层约定、数据源事实、交付要求）
├── requirements.txt       直接依赖清单
├── common/
│   ├── chart_export.py    三课题共用：图表离线化 + 离线就绪状态
│   ├── log_setup.py       三课题共用：日志 handler 装配（终端 + 按天切分文件）
│   └── scheduler_base.py  三课题共用：调度器装配（触发方式、misfire 宽限、启动打印下次触发）
├── topic1_weather/        课题一
├── topic2_market/         课题二
├── topic3_jd/             课题三
└── _deliver/              汇报材料生成脚本
```

每个课题内部分层一致：

| 层 | 文件 | 职责 |
| --- | --- | --- |
| 配置 | `config.py` | 路径、URL、选择器、限速、阈值、调度时刻 |
| 采集 | `fetcher.py` | 只把数据拿回来，不裁剪字段 |
| 清洗 | `clean.py` | 单位换算、异常剔除、字段拆分 |
| 存储 | `db.py` | DDL 与幂等写入（快照表覆盖写 + 历史表只追加） |
| 分析 | `advice.py` / `analyze.py` | 规则与图表，只读数据 |
| 编排 | `main.py` | 按序串联各层 |
| 调度 | `scheduler.py` | APScheduler 定时调用 `main.run_once()`，吞异常不中断。装配在 `common/scheduler_base.py`，本文件只是薄适配层 |
| 日志 | `logger.py` | 薄适配层，只定日志文件名 |
| 测试 | `tests/` | 纯断言计数器，`tempfile` 隔离，不碰真实数据 |

## 抓取纪律

三个数据源都有反爬，**改动采集频率前先读各课题 `CLAUDE.md` 的「实测发现的数据陷阱」**：

- 课题一：同一页面二次访问会被 WAF 阻断，请求间强制冷却 3 秒
- 课题二：未登录只可见前 5 页，第 6 页起触发登录墙；503 是滑动窗口配额，冷却 600 秒恢复
- 课题三：必须登录态，未登录返回「访问频繁」空页

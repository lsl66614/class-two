# crawler-course —— 数据采集课程设计三课题

河南农业大学软件学院《数据采集》课程设计（2026-12-15 ~ 12-26）的三个课题实现。
三个课题共用一套分层范式，各自独立可跑，**三课题均已跑通并出图**。

## 三个课题各是什么

| 课题 | 目录 | 干什么 | 数据源 | 难度 |
| --- | --- | --- | --- | --- |
| 一 城市天气与出行建议 | `topic1_weather/` | 抓郑州 7 天预报与实时观测，清洗入库，出气温趋势/天气分布/出行适宜度三张图，按规则给出逐日出行建议 | 中国气象局 `weather.cma.cn` 的 JSON 接口 | 基础 |
| 二 农产品市场价格 | `topic2_market/` | 抓全国农产品商务信息公共服务平台的苹果行情，按省份/城市做地域价差分析 | `cnhnb.com` 行情列表页 | 基础 |
| 三 电商比价与监控 | `topic3_jd/` | 抓京东笔记本搜索结果，做价格—评价散点、品牌/内存/性价比聚合 | 京东搜索页（React 渲染，需登录态） | 进阶 |

`common/` 是三课题共用的图表离线化模块，`_deliver/` 是汇报材料生成脚本（可选）。

## 安装

需要 Python 3.12（本项目在 3.12.12 上实测通过）。

```bash
# 1) 建虚拟环境（用 uv；也可用 python -m venv .venv）
uv venv .venv --python 3.12

# 2) 装依赖
uv pip install -r requirements.txt --python .venv/Scripts/python.exe

# 3) 课题三还需要装一次浏览器内核（只需一次）
.venv/Scripts/playwright.exe install chromium
```

> 本项目的 `.venv` 是用 uv 创建的，里面**没有 pip**。
> 所以要用 `uv pip ... --python .venv/Scripts/python.exe`，不要用 `.venv/Scripts/python.exe -m pip`。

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

# 课题三：京东比价（需先登录京东）
cd topic3_jd/src && ../../.venv/Scripts/python.exe main.py
# 课题三离线重跑：读 data/raw.jsonl，不联网（调图用，别重抓）
cd topic3_jd/src && ../../.venv/Scripts/python.exe main.py --offline
```

## 产出在哪

```
topic1_weather/output/    temp_trend.html / weather_pie.html / advice_bar.html / result.json
topic1_weather/data/      weather.db（SQLite）
topic2_market/output/     prov_bar.html / price_box.html / city_top.html / dist_table.html / dist_pie.html / result.json
topic3_jd/output/         price_comment_scatter.html / brand_bar.html / ram_pie.html / value_top.html / result.json
```

- 所有 `output/*.html` **双击即可打开，不需要联网**：`common/chart_export.py` 把 pyecharts 默认的
  CDN 引用换成了本地 `assets/echarts.min.js`。
- `result.json` 里都有 `offline_ready` 字段。它为 `false` 就说明这台机器上找不到 echarts 源文件，
  图拷到无网机器会白屏——按控制台告警给出的路径补一份即可。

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
├── common/chart_export.py 三课题共用：图表离线化 + 离线就绪状态
├── topic1_weather/        课题一
├── topic2_market/         课题二
├── topic3_jd/             课题三
└── _deliver/              汇报材料生成脚本
```

每个课题内部分层一致：

| 层 | 文件 | 职责 |
| --- | --- | --- |
| 配置 | `config.py` | 路径、URL、选择器、限速、阈值 |
| 采集 | `fetcher.py` | 只把数据拿回来，不裁剪字段 |
| 清洗 | `clean.py` | 单位换算、异常剔除、字段拆分 |
| 存储 | `db.py` | DDL 与幂等写入 |
| 分析 | `advice.py` / `analyze.py` | 规则与图表，只读数据 |
| 编排 | `main.py` | 按序串联各层 |

## 抓取纪律

三个数据源都有反爬，**改动采集频率前先读各课题 `CLAUDE.md` 的「实测发现的数据陷阱」**：

- 课题一：同一页面二次访问会被 WAF 阻断，请求间强制冷却 3 秒
- 课题二：平台硬上限 5 页，超过不会返回更多数据
- 课题三：必须登录态，未登录返回「访问频繁」空页

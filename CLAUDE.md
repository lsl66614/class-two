# crawler-course —— 数据采集课程设计三课题

河南农业大学软件学院《数据采集》课程设计（2026-12-15 ~ 12-26）的三个课题实现。
三个课题共用一套分层范式，各自独立可跑。**三个课题均已跑通并出图**。

## 技术栈

Python 3.12 + requests + BeautifulSoup4 + pandas + SQLAlchemy + pyecharts + APScheduler + Playwright

## 目录

- `topic1_weather/` —— 课题一 城市天气与出行建议系统（基础）
- `topic2_market/` —— 课题二 农产品市场价格采集与地域差异分析（基础）
- `topic3_jd/` —— 课题三 电商平台商品比价与监控（进阶）
- `common/` —— 三课题共用模块（目前只有图表离线化）
- `.venv/` —— 共享虚拟环境（uv 创建，Python 3.12.12）
- `.probe/` —— 探测阶段抓到的原始页面，仅用于复核，不参与运行

## common/ 共享模块

- `common/chart_export.py`：`render_offline(chart, out_dir, name)`
  渲染 pyecharts 图表后，把 HTML 里的 echarts CDN 引用换成本地 `assets/echarts.min.js`，
  并从本机 node_modules 拷一份 1.1 MB 的 echarts 6.0.0 过去。

  三个课题的 `analyze._write()` 全部改为调用它，**不要各写一份**。
  这是 `DRY` 的具体体现：离线化逻辑改一次，三处同时生效。

## 图表必须离线可开（交付硬要求）

课程汇报要在别的机器上演示，报告也要拷给别人。pyecharts 默认从
`assets.pyecharts.org` 拉 echarts.js，**那台机器没网就是白屏**——不是图坏了，
是依赖没下载下来。

三课题现状：`output/*.html` 全部引用 `assets/echarts.min.js`，双击即可打开。
新增图表时必须走 `common.chart_export.render_offline`，不要直接调 `chart.render()`。

## 配置

- `dsn` —— 每个课题的 `src/config.py` 里一行。默认 SQLite，换 MySQL 只改该行
- 无任何硬编码凭据；不读环境变量以外的密钥

## 运行

```bash
# 课题一
cd topic1_weather/src && ../../.venv/Scripts/python.exe main.py

# 课题二
cd topic2_market/src && ../../.venv/Scripts/python.exe main.py

# 课题三（需先登录京东）
cd topic3_jd/src && ../../.venv/Scripts/python.exe main.py
# 课题三离线重跑（用 data/raw.jsonl，不联网）
cd topic3_jd/src && ../../.venv/Scripts/python.exe main.py --offline
```

## 三个课题的数据源事实（均为实测，详见各 L2）

| 课题 | 可用端点 | 已失效端点 | 限速 |
| --- | --- | --- | --- |
| 一 天气 | `weather.cma.cn/api/weather/view`、`/api/now/{station}` | `www.nmc.cn/rest/weather`、`weather.com.cn/data/cityinfo` | 3 秒 |
| 二 农产品 | `cnhnb.com/hangqing/cdlist-<品类>-0-<省>-0-0-<页>/`，**平台硬上限 5 页** | `p2.html`（301） | 5 秒 |
| 三 京东 | 搜索页 `div[data-sku]`，**必须登录态** | `li.gl-item`（旧版） | 8 秒 |

## 交付物共性约定

- 图表**不依赖外网**：三课题的 HTML 全部引用本地 `assets/echarts.min.js`，双击即可打开。
  新增图表必须走 `common.chart_export.render_offline`，不要直接 `chart.render()`
- 原始数据落 `data/`，图表与 `result.json` 落 `output/`
- 每个课题的 L2 记录「实测发现的数据陷阱」，不要只写功能
- **离线重跑能力**：只有课题三有 `--offline`（读 `data/raw.jsonl`）。
  课题一、二的 `main.py` 每次都联网，想只重出图就直接调 `analyze` 层，
  不要为改一张图去重新抓一遍数据源（会被限速，也浪费对方资源）

## 分层约定（三个课题一致）

| 层 | 文件 | 职责 |
| --- | --- | --- |
| 配置 | `config.py` | 路径、URL、选择器、限速、阈值。唯一可改常量处 |
| 采集 | `fetcher.py` | 只负责把数据拿回来，不裁剪字段 |
| 清洗 | `clean.py` | 单位换算、异常剔除、字段拆分，产出规整表 |
| 存储 | `db.py` | DDL 与幂等写入。上层不写 SQL |
| 分析 | `advice.py` / `analyze.py` | 规则与图表，只读数据 |
| 编排 | `main.py` | 按序串联各层，不含业务细节 |

新增数据源时只改 `fetcher.py`，其余层不动。


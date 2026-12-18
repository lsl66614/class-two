# 课题二：惠农网农产品行情采集与地域差异分析 —— 可移植包

给其他 agent / 其他机器使用的完整课题二。**先读 `SKILL.md`**（技能包正文，含全部实测事实与纪律），本文件只讲怎么上手。

## 包内容

```
SKILL.md                     技能包正文：数据源事实、限流纪律、采集流程、断点、调度适配器
README.md                    本文件
requirements.txt             直接依赖清单
common/                      三课题共用模块（本包只带课题二用到的三个 + echarts.min.js）
  chart_export.py            图表离线化（render_offline / offline_status / portable）
  log_setup.py               日志装配（终端 + 按天切分文件，encoding=utf-8）
  scheduler_base.py          调度装配（cron/interval、misfire、启动打印下次触发）
  assets/echarts.min.js      离线图表依赖（1.1 MB，勿删）
topic2_market/
  CLAUDE.md                  L2 文档：成员清单、断点设计、采集事故记录、关键事实
  src/                       十层代码：config/fetcher/clean/db/analyze/main/
                             checkpoint/scheduler/logger/report
  tests/                     7 个测试文件，205 条断言
```

**不含**（都可重生成）：`data/market.db`（568K 真实数据，如需带上请自行复制）、`logs/`、`output/` 图表、`__pycache__`。

## 其他 agent 怎么用

1. **加载技能**：把 `SKILL.md` 作为技能/系统提示注入，或让 agent 先读它再动手。
2. **解压**：`topic2-package/` 整个目录拷到目标机器任意位置（路径无关，`config.py` 按 `__file__` 定位）。
3. **建环境**：`python -m venv .venv && .venv/Scripts/python -m pip install -r requirements.txt`（Python 3.10+）。
4. **验证**：按 SKILL.md 第 9 节跑 7 个测试（205 条断言全过才算环境就绪）。
5. **采集**：`python main.py --provinces 全国`（轻量 79 组合）起步；全量 632 组合见 SKILL.md 第 10 节。
6. **定时**：SKILL.md 第 7 节——薄适配层 `scheduler.py` + 平台计划任务（cron/systemd/schtasks 任选）。

## 浏览器说明

采集链路**不依赖浏览器**（requests 直取 SSR HTML）。SKILL.md 第 8 节说明何时需要浏览器（复核页面结构、登录墙 A/B、截图证据），以及用**你所在 agent 的内置浏览器**替代 ego 浏览器的方法。

## 从本包到官方要求的映射

| 官方要求 | 落点 |
| --- | --- |
| 品种、产地、价格、单位、报价日期 | `market_quote` 全字段 |
| 统一换算元/公斤 | `clean.py` `JIN_TO_KG=2.0` |
| 异常值剔除 | `PRICE_MIN/MAX` 阈值 + 日期校验 |
| 按品种价格区间分布 | `price_bins_by_breed` + report 第六节 |
| 各省份同品种均价柱状图 | `breed_prov_bar.html` + report 同品种跨省对比 |
| 价格区间分布表 | `dist_table.html` + report |
| Requests 构造参数 | URL 参数构造（该站无 JSON 端点，报告第八节如实写明） |
| MySQL 或 SQLite | SQLite 默认，DSN 一行换 MySQL |
| PyECharts | pyecharts，10 张离线 HTML |
| APScheduler 定时 | `scheduler.py` + `common/scheduler_base.py` |

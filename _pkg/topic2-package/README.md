# 课题二：惠农网农产品行情采集与地域差异分析 —— 可移植包

给其他 agent / 其他机器使用的完整课题二。**先读 `SKILL.md`**（技能包正文，含全部实测事实与纪律），本文件只讲怎么上手。

## 给对方 agent 的开局提示词（直接复制，改一行路径）

给其他 agent 发这段，让它以库为准接着采：

```
你接手一个农产品行情采集系统（课题二），代码包已解压在 <包路径>。

【数据基底】data/market.db 是源机 2026-12-17/12-18 真实采集的快照（1080 行：
苹果 551 + 土豆 217，历史表两个采集日，覆盖 24 省 / 111 市 / 50 品种）。
它不是你采的，但以它为准——你的采集从第 3 天（2026-12-19）接着往历史表追加。

【开工三步】
1. python verify.py（267 条断言 + 组合展开 + 出图链路，全过才算环境就绪）
2. cd topic2_market/src && python main.py --offline（不联网，11 张图应全出，
   db_total_rows=1080、coverage 24/111/50——对不上先查数据再查代码）
3. 首次真实采集：python main.py --provinces 全国（按 SKILL.md 限流纪律：
   每轮 9 请求 + 600s 冷却，断点续抓，不要并发）

【纪律】
- 历史表按 fetched_date 追加、快照表按唯一键幂等——重复采不产生重复行
- 不要反向合并：只往这个库写，不要把库拷走或清空
- 报告里引用覆盖数字时注明「含源机采集」；你采的第 3 天起单独声明
- 库要清空重来：删 data/market.db，首次跑自动建空库（这会丢掉源机两天数据，
  除非你确认要从零开始）

【技能正文】先读 SKILL.md：数据源实测事实（URL 结构、无 JSON 端点、登录墙判定）、
限流红线、断点续抓、定时适配器、排障 11 种症状——全部实测过，不要凭印象改。
```

## 包内容

```
SKILL.md                     技能包正文：数据源事实、限流纪律、采集流程、断点、调度适配器、排障
README.md                    本文件
verify.py                    一键自检（267 断言 + 组合展开 + 出图链路，解压后第一条命令）
requirements.txt             直接依赖清单（== 精确锁版本，见文件头说明）
common/                      三课题共用模块（本包只带课题二用到的三个 + echarts.min.js）
  chart_export.py            图表离线化（render_offline / offline_status / portable）
  log_setup.py               日志装配（终端 + 按天切分文件，encoding=utf-8）
  scheduler_base.py          调度装配（cron/interval、misfire、启动打印下次触发）
  assets/echarts.min.js      离线图表依赖（1.1 MB，勿删）
topic2_market/
  CLAUDE.md                  L2 文档：成员清单、断点设计、采集事故记录、关键事实
  src/                       十层代码：config/fetcher/clean/db/analyze/main/
                             checkpoint/scheduler/logger/report
  tests/                     9 个测试文件，267 条断言
```

**含**（本「含数据版」）：`data/market.db`（581K 真实采集数据，见下方交接说明）。

**不含**（都可重生成）：`logs/`、`output/` 图表、`__pycache__`。

## 库数据交接说明（重要）

`data/market.db` 是**源机 2026-12-17/12-18 真实采集的快照**（1080 行：苹果 551 + 土豆 217 快照、
历史表两个采集日，覆盖 24 省 / 111 市 / 50 品种），不是演示数据，也不是空库。

- **首次 `--offline` 直接出 11 张图**，`result.json` 的 `db_total_rows` 就是这份数据的规模
- **首次真实采集**（`main.py --provinces 全国`）会向历史表**追加** `fetched_date=当天` 的行，
  走势图从 12-17/12-18 两个点开始接着画——库的设计（快照幂等覆盖 + 历史表按采集日追加）
  天然支持「源机采过的接着对方采」
- **不要反向合并**：源机与本机各自往自己的库写，不要把本机库拷回源机合并（SQLite 单写者，
  各自增长即可；要合并得导出 SQL 手工做，不值得）
- 报告里引用数字（24 省 / 111 市 / 50 品种）时注明「含源机采集」，出处要交代
- 想清空重来：删 `data/market.db`，首次跑自动建空库

## 其他 agent 怎么用

1. **加载技能**：把 `SKILL.md` 作为技能/系统提示注入，或让 agent 先读它再动手。
2. **解压**：`topic2-package/` 整个目录拷到目标机器任意位置（路径无关，`config.py` 按 `__file__` 定位）。
3. **建环境**：`python -m venv .venv && .venv/Scripts/python -m pip install -r requirements.txt`（Python 3.10+）。
4. **验证**：`python verify.py`（267 条断言 + 组合展开 + 出图链路一次验完，全过才算环境就绪）。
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
| PyECharts | pyecharts，11 张离线 HTML |
| APScheduler 定时 | `scheduler.py` + `common/scheduler_base.py` |

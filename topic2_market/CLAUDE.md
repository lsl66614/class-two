# topic2_market/ —— 课题二 农产品市场价格采集与地域差异分析

> L2 | Parent: ../CLAUDE.md

抓惠农网行情列表页的苹果报价，把「元/斤」统一成「元/公斤」，拆出省/市/县三级产地，
入库后按省份、城市、品种做聚合，出四张图说明地域价格差异。

## 成员

- `src/config.py`: 配置中枢。URL 模板、品类 ID、省份 ID 表、DSN、限速、价格阈值
- `src/fetcher.py`: 采集层。`fetch_page()` / `crawl()`，解析 `li.market-list-item` 的四个 span
- `src/clean.py`: 清洗层。价格解析、斤→公斤换算、产地拆省市区、异常值剔除
- `src/db.py`: 存储层。`market_quote` 表，唯一键 `(category, trade_date, product, place)` 幂等
- `src/analyze.py`: 可视化层。省份均价柱状、价格箱线、高价城市 TOP15、价格区间饼图
- `src/main.py`: 编排入口。品类×省份组合在此展开，默认 4 个组合
- `data/market.db`: SQLite 库
- `output/`: 四张 HTML 图 + `result.json`

## 关键事实（全部实测）

- **分页路径**：`/hangqing/cdlist-<品类ID>-0-<省ID>-0-0-<页>/`。省ID=0 为全国不限
- **平台硬上限 5 页**：第 6 页起返回的页面不含列表项（HTML 里只剩 1 条分页链接、无总条数文案）。
  无论声明总数是 378 还是 94，免费可见都只有 5 页 = 75 条。这不是抓取失败，是展示限制
- **限流**：2.5 秒间隔连打 20 次会触发 503。稳定值 `PAGE_INTERVAL_SEC = 5.0`，503 冷却 45 秒
- **单位**：页面是「元/斤」，需 ×2 换算「元/公斤」。`JIN_TO_KG = 2.0`
- **产地串无分隔**：「云南昭通市」是省名+市名连写，贪婪正则会把整串当省名。
  必须拿 `config.PROVINCES` 做前缀匹配，不能用正则猜
- `p2.html` 这种路径返回 301，无效；只有 cdlist 路径的页码递增有效

## 运行

```bash
cd src && ../../.venv/Scripts/python.exe main.py
```

[PROTOCOL]: 更新本头后同步检查 ../CLAUDE.md

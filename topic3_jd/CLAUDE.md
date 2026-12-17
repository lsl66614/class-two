# topic3_jd/ —— 课题三 电商平台商品比价与监控（进阶）

> L2 | Parent: ../CLAUDE.md

用真实浏览器带登录态抓京东搜索页的笔记本商品（**两个关键词：笔记本电脑 / 游戏本**），
抽出品牌、系列、型号、成色与 CPU/内存/硬盘/屏幕规格，去重入库，
出价格-热度散点图并筛高性价比；型号维度回答「同系列内哪一款值得买」。

## 成员

- `src/config.py`: 配置中枢。登录态 profile 路径、关键词列表、页数上限、实测选择器、限速、价格阈值
- `src/fetcher.py`: 采集层。playwright-cli 子进程驱动真实 Chrome；滚动触发懒加载；
  `load_raw()` 读已落盘数据跳过联网、`save_raw()` 把联网结果落盘供重放
- `src/clean.py`: 清洗层。品牌归一（别名→厂商）、系列归属校验、**型号抽取**（系列前/后两种排版、
  版本词、容量与尺寸排除）、成色判定、CPU 型号正则、容量 token 按大小归属内存/硬盘、热度三口径解析
- `src/db.py`: 存储层。三张表：`jd_item`（有 sku，最新快照，覆盖写）、
  `jd_item_nosku`（无 sku 兜底）、`jd_price_history`（每次采集的价格，主键含 `fetched_date`，只追加）。
  `query_stats()` 返回 `by_brand`/`by_series`/`by_cpu`/`by_model`/`series_spread`/`by_keyword`/
  `by_condition`/`price_trend`；老库缺 `model` 列时由 `_migrate()` 自动 ALTER 补齐
- `src/analyze.py`: 可视化层。价格-热度散点（对数轴）、品牌均价柱状、内存分布饼图、高性价比 TOP12、
  采集日均价走势（读历史表，单日降级）、**型号均价横向柱**、**同系列价差堆叠柱**、**关键词均价对比**；
  把 pyecharts 的 CDN 引用换成本地 `output/assets/echarts.min.js`
- `src/logger.py`: 日志适配层。`setup(component)` 同时输出终端与 `logs/jd.log`
  （按天切分，保留 30 天）。handler 装配在 `common/log_setup.py`
- `src/main.py`: 编排入口。`--offline` 走已抓数据，否则先检登录态；
  换关键词的冷却由本层负责（`KEYWORD_INTERVAL_SEC`），`fetcher` 只管单关键词内部翻页；
  `result.json` 带 `stale` 字段
- `src/scheduler.py`: 调度层。cron（默认每日 09:00）或 interval 二选一，`--once` 立即跑一次
- `data/raw.jsonl`: 已抓原始数据（当前 62 条去重后行，京东「笔记本电脑」前 2 页）
- `data/jd.db`: SQLite 库
- `logs/`: 按天切分的日志文件
- `tests/test_clean.py`: 清洗层与存储层回归测试，77 条断言（用临时库，不碰生产数据）
- `output/`: 八张 HTML 图（scatter/brand_bar/ram_pie/value_top/model_bar/series_spread/keyword_bar）
  + `price_trend.html`（单日降级为空串）+ `result.json` + `assets/echarts.min.js`

## 快照表回答不了"降价了吗"

`jd_item` 主键是 `sku`，同一商品再次采集走 UPDATE，旧价格永久丢失。因此：
- **要回答"这款降价了吗"，必须读 `jd_price_history`**（主键 `(sku, fetched_date)`，只追加）
- 同一天内多次采集只保留最后一次：日粒度走势不需要区分同一天内的抖动，
  精确到秒会让"隔天降价"的信号被同日噪声淹没。原始秒级时间仍在 `fetched_at` 里
- 无 sku 的行**不进历史表**：连"是不是同一件商品"都无法确认，跨日比较没有意义
- 走势图只统计全新：二手成交价波动与新品不在一个量级，混进来会让曲线失真
- 历史表是 2026-12-17 才加的，此前采集的数据不在里面，因此首次跑必然是单点、
  走势图返回空串。**这是正常状态，不是错误**

## 关键事实（2026-12-16 实测）

### 选择器：旧版全废

| 选择器 | 命中数 | 结论 |
| --- | --- | --- |
| `li.gl-item` | 0 | 旧版结构，已彻底失效 |
| `div.gl-i-wrap` | 0 | 同上 |
| `.gl-warp > li` | 0 | 同上 |
| **`div[data-sku]`** | **60/页** | 唯一可用锚点 |

新版是 React + CSS Modules，类名带哈希（`_price_9y3st_31`）。**只写属性锚点与类名前缀**
（`[class*="_price_"]`），不写死哈希值，否则京东每次发版都要改代码。

### 商品卡片字段

- 标题：卡片内所有 `[title]` 属性里**最长**的那个。卡片里还有「5万+条评价」这类 title，取最长可避开
- 价格：两种格式并存 —— `¥7436.65`（带两位小数）与 `¥7428`（无小数）。
  正则必须同时吃下：`(\d+)(?:\.(\d+))?`
- 店铺：`[class*="_name_3z0zc"]`
- 热度：`[class*="_goods_volume"]`，是混合文本

### 三个会污染结论的坑

**1. 品牌与系列混写。** 标题里「拯救者」「小新」「ThinkPad」是联想的系列，不是厂商。
若按最长的词匹配，会得到「拯救者 37 款」盖过「联想 29 款」的荒唐结果。
必须两级：`_BRAND_ALIAS` 把别名映射到厂商，`_SERIES_OWNER` 校验系列归属。
归一后：联想 69 款、苹果 11 款、机械革命 7 款。

**2. 二手混排。** 102 条里 29 条是二手（28%），二手均价 2019、全新 5326，**差 2.6 倍**。
品牌/系列/CPU 三个聚合**只统计全新**，成色对比单独出 `by_condition`。

**3. 热度是长尾分布。** 中位数 1 万、最高 100 万，跨两个数量级。
线性轴下 90% 的点挤在底部一条线，图等于废掉 → y 轴必须用 `type_="log"`。

### 热度三口径

同一商品通常只有其中一类，不能混为一谈：

| 卡片文本 | 口径 | 可信度 |
| --- | --- | --- |
| `5万+条评价` | 评价数 | 最可靠（真实评价条数），但只 11/102 条有 |
| `已售20万+` | 销量 | 91/102 条有，是主口径 |
| `400+人种草` | 互动数 | 兜底 |

`clean.parse_heat()` 返回 `(数值, 口径)`，`db` 存 `heat` + `heat_kind` 两列。
散点图副标题必须写明「优先取评价数，缺失时退回销量」，否则纵轴含义失真。

### 其他

- **未登录必失败**：直连返回「京东验证」页，`div[data-sku]` 计数为 0
- **首页也会风控**：playwright 独立 profile 访问 `www.jd.com` 返回「内容太火爆了」
- **登录态来源**：Mega/ego 浏览器登录后导出 Cookie，注入 `.jdprofile`（账号 `qmb2817…`）
- **容量 token 无关键词**：标题里「16G 1T」「16GB+512GB」都不写「内存/固态」，
  按数值大小归属（4~128 → 内存，256~8192 → 硬盘）比找关键词可靠
- **图表离线可用**：pyecharts 默认从 `assets.pyecharts.org` 拉 echarts.js，
  演示机没网就是白屏。`common.chart_export.render_offline()` 把本机 echarts 6.0.0 拷到
  `output/assets/` 并替换 HTML 里的引用。`analyze` 只调它，不自己实现
- **散点图 pyecharts 坑**：`Scatter.add_xaxis` 必须传空列表，数据全走 `add_yaxis` 的 `[x, y]` 对。
  把 x 值也塞进 `add_xaxis` 会让 echarts 按类目轴解析，y 变成 x 的副本

## 登录态：判据是 Cookie，不是页面文案

早期 `is_logged_in()` 查页面正文里的「我的订单」。那个文案只出现在**搜索页**顶部导航，
京东**首页**的 `innerText` 取不到，于是同一个会话两个答案（首页 `false`、搜索页 `true`），
判据跟着「当前停在哪个页面」漂移，产生假阴性。

现在改读 Cookie。Cookie 是**浏览器级状态，与当前页面无关**：

| Cookie | 含义 |
| --- | --- |
| `JSESSIONID` | **未登录时也存在，不能当判据** |
| `unick` | 登录后的昵称 |
| `sdtoken` | 登录令牌 |
| `_pst` | 登录态标记 |
| `thor` | 登录凭据 |

`_LOGIN_COOKIES` 四者任一命中即判已登录。`document.cookie` 读不到 httpOnly，
必须走 `playwright-cli cookie-list`（等价 CDP `Network.getAllCookies`）。

**不需要单独做「保存登录信息的系统」**：登录态就是浏览器运行时状态，`.jdprofile` 目录
（`.gitignore` 用 `.jdprofile*/` 通配忽略，换目录名也不会漏）就是它的持久化。
`ensure_session()` 负责在浏览器进程被关掉后重开一次，
Cookie 自动恢复。换机器重新登录一次即可，没有要额外维护的东西。

## 风控：拦截页与空结果必须分开

两者在 DOM 上完全一样——都没有 `div[data-sku]`——但含义相反：

| 现象 | 含义 | 正确动作 |
| --- | --- | --- |
| 页面含「访问频繁」/ 标题含「京东验证」 | 被风控拦截 | **立即停手**，等冷却窗口 |
| 无拦截文案、确实没有商品 | 正常空结果 | 换关键词 |

不分就会在风控状态下把剩余页数全打完，只会让冷却窗口更长。因此 `_SCRAPE_JS` 返回
`blocked` 标记，0 命中时先看它，被拦就抛 `RiskBlocked`，由 `main` 转成 `SystemExit`。

**风控粒度是 IP 级，不是账号级**。实测：ego 浏览器（同账号同 IP）先能搜到 30 条，
连续测试几十次后同一个 ego 也被拦。判断方法是「换个浏览器能不能搜」——
如果换浏览器也被拦，就是 IP 配额耗尽，只能停手等；此时改 Cookie、换 profile 都无用。
冷却窗口以十分钟计，实测等 150s、240s、300s 仍被拦。

### headless 的 UA 是独立的拦截特征

`playwright-cli` 默认 headless，UA 里带 `HeadlessChrome/153.0.0.0`。
京东按这个特征直接拦搜索接口，**Cookie 完全有效也照样返回「访问频繁」**。
必须 `--headed` 打开（`config.HEADED`）。实测同一 profile 同一 Cookie：
headless 被拦、headed 命中 30 条。

### profile 会被标记，要换新的

`.jdprofile` 在 2026-12-17 之前被 headless 反复请求过，已被打上标记：
即使改成 headed、Cookie 全对，搜索页仍返回「访问频繁」，而同一时刻新建的
`.jdprofile2` 一次就命中 30 条。被标记后换 profile 目录是最省事的解法。

## 分页：`page` 参数几乎失效

**这是本项目最反直觉的一条**。京东 2026 版搜索页在滚动加载模式下，
URL 的 `page` 参数基本不生效：实测 `page=1` 与 `page=2` 各 60 条，
**sku 交集 56 个（95%）**。第 2 页只贡献 3 条新商品。

因此 `search_keyword()` 必须**跨页按 sku 去重**，并在重叠过半时告警。
不去重的后果：清洗阶段「重复」数暴涨、有效条数腰斩。
实测 120 条原始数据按 sku 去重后只剩 62 条。

要真正拿到第 2、3 页，得靠滚动加载或点「下一页」按钮，改 URL 无效。
**这条尚未实测验证**（IP 处于风控冷却中），下次开工第一件事是验证。

## 关键词与页数（2026-12-17 升级）

方案原文是「前 2-3 页」，`MAX_PAGES` 从 2 提到 **3**（方案上限）。
关键词从一个扩到两个：`KEYWORDS = ["笔记本电脑", "游戏本"]`。

为什么值得多花一倍的请求：单关键词只能做「一台机器 vs 另一台机器」的比价，
回答不了「细分品类的价格结构」。两个关键词才有 `by_keyword` 与 `keyword_bar`——
同一平台同一次采集下，游戏本均价 15000、笔记本电脑 9494，这个差就是「游戏本溢价」的量化。

**代价与当前状态**：2026-12-17 17:15 实测第 1 页即被风控拦截（`RiskBlocked`），
所以 `data/raw.jsonl` 与库内数据仍只有「笔记本电脑」单关键词 62 条。
`keyword_bar` 在只有 1 个关键词时返回空串，`by_keyword` 只有一行——**这是正常的降级，不是 bug**。
风控冷却后重跑 `main.py`（不带 `--offline`）即可补齐第二个关键词。

## 型号抽取：规则替代 LLM

方案原文写「**可以**利用大语言模型（LLM）从标题中提取商品品牌与型号」——"可以"是可选，
本实现用确定性规则，输出同一组字段（`brand`/`series`/`model`）。

为什么不用 LLM：型号是强规律字符串（字母+数字），正则在实测标题上准确率更高、
零网络依赖、零费用、结果可复现。方案要的是"抽出品牌与型号"这个能力，不是"必须调用模型"。

`extract_model(title, brand, series)` 的判定顺序（顺序即优先级）：

1. **苹果**：`MacBook (Air|Pro|Neo) [+ 两位数字]`，如 `MacBookAir`、`MacBookNeo`。
   Neo 是 2026 年在售的第三条产品线，只写 Air|Pro 会漏
2. **系列词之后**：`拯救者Y9000P` → `Y9000P`；`小新Pro16` → `Pro16`；`ThinkBook16+` → `16+`
3. **系列词之前**：`联想Y9000P拯救者` → `Y9000P`（促销语不会长成"字母+数字"）
4. **排除项**：`16G`/`1T` 是容量、`16英寸` 是尺寸、系列词后单个数字（`小新16`）多半也是尺寸——
   这三种都不猜，返回 `None`
5. **版本词并入**：`天选5 Pro` → `5Pro`、`暗影精灵9 Plus` → `9Plus`。数字后面跟版本词时，
   那个数字就不是尺寸了，是型号序号
6. **尾字母归一**：`Y9000p` → `Y9000P`。不归一会在聚合里拆成两个型号

实测覆盖率 46/62 = **74%**。没抽到的 16 条里，13 条是白牌（`UIG`/`极械`/`戴睿`，无品牌无系列，
本来就没有型号可抽），3 条是「小新16」「昭阳·悦Pro」这类只有尺寸或没有系列词的写法。

## 冷却只管导航，不管本地 eval

`_cli(..., throttle=True)` 只标在 `goto` 与 `open` 上。风控数的是打给 `search.jd.com`
的**请求次数**；对已加载页面发 `eval`（滚动、读 DOM、取 Cookie）不产生新的搜索请求。

早期实现所有 `_cli` 调用统一冷却 8 秒，`scroll_to_load()` 有 7 次 `eval`，
单页光滚动就要 **56 秒**——跑得慢还不降低风险。改为按需节流后降到 **21.7 秒**。

## 快照表要清旧行，`raw.jsonl` 要写

两条都是「有读无写」的半成品，2026-12-17 补齐：

- **`jd_item` 是快照表，不是累计表**。京东每页排序会变，本轮与上轮只部分重叠，
  不清理就会同时躺着两个时刻的价格，聚合与出图把它们当同一时刻算，均价与排名全失真。
  实测踩过：181 行里 96 行是上一轮的陈旧值。`upsert_items()` 现在按 keyword 作用域
  清掉本轮没再出现的行；多关键词分批采集不会误删别的关键词
- **`raw.jsonl` 原来只有 `load_raw()` 没有 `save_raw()`**。联网抓的数据从不落盘，
  `--offline` 永远在重放某次手工导出的旧快照。实测踩过：联网抓了 120 条新数据，
  `--offline` 仍重放 2026-12-16 的 102 条

## 运行

```bash
# 离线重跑（不联网，用 data/raw.jsonl）
cd src && ../../.venv/Scripts/python.exe main.py --offline

# 联网重抓（需先在 ego 浏览器登录京东，Cookie 已注入 .jdprofile）
cd src && ../../.venv/Scripts/python.exe main.py

# 常驻调度（每日 09:00）
cd src && ../../.venv/Scripts/python.exe scheduler.py
cd src && ../../.venv/Scripts/python.exe scheduler.py --once   # 立即跑一次

# 测试（清洗 + 历史表，用临时库）
cd .. && ../.venv/Scripts/python.exe tests/test_clean.py
```

> `scheduler.py --once` **会真实联网采集**。未登录时它只记一行 error 就退出，不会中断调度器。
> 想验证调度链路是否连通，用桩替换 `main.run_once` 再调 `scheduler.run_once_job()`。

## 本机环境坑

- **`playwright-cli` 是 npm 的 `.cmd` 包装器，没有 `.exe`，两个坑叠在一起**。
  `fetcher` 因此解析成 `[node, playwright-cli.js]` 直接调用，**不要退回裸命令名**：
  1. `subprocess.run` 不走 shell、不按 PATHEXT 补全扩展名，直接传 `"playwright-cli"`
     会抛 `FileNotFoundError: [WinError 2]`
  2. 即便解析到 `.cmd`，cmd.exe 仍把 URL 里的 `&` 当命令分隔符：
     `...?keyword=笔记本电脑&enc=utf-8&page=1` 被截成三条命令，报
     `'enc' 不是内部或外部命令`。改成 node + JS 入口后没有 shell 参与，URL 原样传递
- **两个 playwright-cli 版本并存，会话注册表互不可见**。全局 `AppData\Roaming\npm\playwright-cli.CMD`
  是 **0.1.13**（`fetcher` 用的），`npx @playwright/cli@latest` 是 **0.1.26**。
  用后者开的会话，前者 `list` 看不到并报 `Browser 'jd' is not open`。调试时先确认用的是哪个

## 实测结论（102 条，其中全新 73）

- 成色：全新均价 5326（2099–15499），二手均价 2019（688–3096）
- 厂商均价（仅全新）：苹果 8495 > 华硕 5996 > 机械革命 5062 > 联想 4797 > 荣耀 3789
- 系列均价（仅全新）：MacBook 8495 > 华硕 a豆 7267 > 拯救者 5804 > 天选 4725
  > ThinkPad 4349 > 小新 4333 > MagicBook 3789 > 来酷 3541
- 内存主流：16 GB 占 38/53 条（72%），其次 8 GB（6 条）、32 GB（4 条）
- CPU：i7-14650HX 均价 6135 最高，i5-13420H 3538 最低

[PROTOCOL]: 更新本头后同步检查 ../CLAUDE.md

/**
 * [INPUT]: 依赖 ego-browser 注入的全局 useTaskSpace / task.page / page.evaluate 等 API；
 *          依赖 node:fs/promises 写盘。不读 config.py，关键词与页数在本文件顶部改。
 * [OUTPUT]: 产出 .jd-ego/raw-<关键词>.jsonl 与 .jd-ego/raw-all.jsonl，每行一个商品卡片
 *           {sku,title,price,shop,comment,volume,keyword,page}，与 data/raw.jsonl 同构。
 * [POS]: topic3_jd 采集层的第二条通道。fetcher.py 走 playwright-cli，风控期拿不到数据时用本脚本
 *        经 ego-browser 补齐；两者产出同一种 JSONL，下游 clean/db 完全一致。
 * [PROTOCOL]: Update this header on change, then check CLAUDE.md
 */
// 京东搜索页采集（ego-browser）：点击分页控件翻页，URL 的 page 参数不驱动 SPA。
// 实测：goto ?page=2 后 active 仍是 1；点击 _pagination_item_ 文本为 "2" 才换内容。
// 关键点：点击后必须校验 active 页码，不生效就重试——滚动后立刻点击会命中正在回收的虚拟列表节点。
//
// 运行：ego-browser nodejs -e "await import('file:///<项目根>/topic3_jd/src/crawl_ego.mjs')"
// 前置：ego 浏览器已登录京东。抓完把 .jd-ego/raw-all.jsonl 拷成 topic3_jd/data/raw.jsonl，
//       再跑 main.py --offline 入库。
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

// 输出目录按**本脚本位置**推出来，不写死盘符：交付包换台机器、
// 换个盘符、换个目录名都能直接用。src/ → topic3_jd/ → 项目根。
const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.resolve(HERE, "..", "..", ".jd-ego");
const KEYWORDS = ["笔记本电脑", "游戏本"];
const PAGES = 3;

const task = await useTaskSpace("jd-full-scrape");
const page = task.page("p1");
await fs.mkdir(OUT, { recursive: true });   // .jd-ego 已进 .gitignore，可能是空的或不存在

const SCRAPE = () => {
  const cards = Array.from(document.querySelectorAll('div[data-sku]'));
  return cards.map(c => {
    let title = '';
    for (const n of c.querySelectorAll('[title]')) {
      const t = (n.getAttribute('title') || '').trim();
      if (t.length > title.length) title = t;
    }
    const pe = c.querySelector('[class*="_price_"]');
    let price = null;
    if (pe) {
      const m = pe.textContent.replace(/\s/g, '').match(/(\d+)(?:\.(\d+))?/);
      if (m) price = parseFloat(m[1] + (m[2] ? '.' + m[2] : ''));
    }
    const se = c.querySelector('[class*="_name_3z0zc"]');
    const ve = c.querySelector('[class*="_goods_volume"]');
    const vol = ve ? ve.textContent.trim() : '';
    const cm = vol.match(/([\d.]+[万wW]?\+?)\s*条评价/);
    return { sku: c.getAttribute('data-sku'), title, price,
             shop: se ? se.textContent.trim() : '', comment: cm ? cm[1] : '', volume: vol };
  });
};

async function scrollAll() {
  for (let i = 1; i <= 6; i++) {
    await page.evaluate((f) => window.scrollTo(0, document.body.scrollHeight * f), i / 6);
    await page.waitForTimeout(1100);
  }
  await page.evaluate(() => window.scrollTo(0, 0));
}

async function activePage() {
  return await page.evaluate(() => {
    const n = document.querySelector('[class*="_pagination_item_"][class*="_active_"]');
    return n ? (n.innerText || '').trim() : null;
  });
}

async function clickPage(n) {
  for (let attempt = 1; attempt <= 3; attempt++) {
    const ok = await page.evaluate((target) => {
      const items = Array.from(document.querySelectorAll('[class*="_pagination_item_"]'));
      const t = items.find(x => (x.innerText || '').trim() === String(target));
      if (!t) return false;
      t.click();
      return true;
    }, n);
    if (!ok) return { ok: false, reason: `item ${n} not found` };
    await page.waitForTimeout(2000);
    const cur = await activePage();
    if (cur === String(n)) return { ok: true };
    console.log(`  click ${n} attempt ${attempt}: active=${cur}, retry`);
    await page.waitForTimeout(1500);
  }
  return { ok: false, reason: `active never became ${n} after 3 tries` };
}

const all = [];
for (const kw of KEYWORDS) {
  const seen = new Set();
  const kwRows = [];
  const url = `https://search.jd.com/Search?keyword=${encodeURIComponent(kw)}&enc=utf-8&page=1`;
  await page.goto(url);
  await page.waitForTimeout(2200);
  await scrollAll();

  for (let p = 1; p <= PAGES; p++) {
    if (p > 1) {
      const r = await clickPage(p);
      if (!r.ok) { console.log(`  page ${p} click failed: ${r.reason}, stop this keyword`); break; }
      await scrollAll();
    }
    const rows = await page.evaluate(SCRAPE);
    const fresh = [];
    for (const r of rows) {
      if (!r.sku || seen.has(r.sku)) continue;   // 页内重复也要挡：虚拟列表会重复渲染同一 sku
      seen.add(r.sku);
      r.keyword = kw;
      r.page = p;
      fresh.push(r);
    }
    kwRows.push(...fresh);
    console.log(`  [${kw}] page ${p}: dom ${rows.length}, fresh ${fresh.length}, active=${(await activePage())}`);
  }
  all.push(...kwRows);
  await fs.writeFile(`${OUT}/raw-${encodeURIComponent(kw)}.jsonl`,
    kwRows.map(r => JSON.stringify(r)).join("\n") + (kwRows.length ? "\n" : ""), "utf8");
  console.log(`  [${kw}] saved ${kwRows.length}`);
  if (kw !== KEYWORDS[KEYWORDS.length - 1]) {
    console.log("  keyword interval 15s");
    await page.waitForTimeout(15000);
  }
}
await fs.writeFile(`${OUT}/raw-all.jsonl`, all.map(r => JSON.stringify(r)).join("\n") + "\n", "utf8");
console.log("TOTAL", all.length);

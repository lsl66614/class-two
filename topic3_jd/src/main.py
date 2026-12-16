"""
[INPUT]: 依赖 fetcher/db/clean/analyze 四个同目录模块
[OUTPUT]: 导出 run_once(keywords, pages, offline) 完成抓取→清洗→入库→出图，并可作为脚本运行
[POS]: topic3_jd 的编排入口。offline=True 时读 data/raw.jsonl 而非联网，供反复调参用
[PROTOCOL]: 更新本头后同步检查 topic3_jd/CLAUDE.md
"""

import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# common/ 是三课题共用模块，不在 src 下，必须单独加进搜索路径
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))

import chart_export
import analyze
import clean
import config
import db
import fetcher


def run_once(keywords=None, pages: int = config.MAX_PAGES, offline: bool = False) -> dict:
    keywords = keywords or config.KEYWORDS
    fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if offline:
        print("[1/4] 离线模式：读 data/raw.jsonl，不联网")
        all_rows = fetcher.load_raw()
    else:
        print("[0/4] 检查登录态")
        if not fetcher.is_logged_in():
            raise SystemExit("未检测到京东登录态。请先在内置浏览器里登录，"
                             "否则搜索页会返回「访问频繁」空页。")
        print("      已登录")

        print(f"[1/4] 抓取 {len(keywords)} 个关键词，每个 {pages} 页")
        all_rows = []
        for kw in keywords:
            print(f"  {kw}")
            rows = fetcher.search_keyword(kw, pages)
            all_rows.extend(rows)
            print(f"    小计 {len(rows)} 条")

    print(f"\n[2/4] 清洗（原始 {len(all_rows)} 条）")
    df, report = clean.clean(all_rows)
    print(f"      有效 {report['clean']} 条；无标题 {report['drop_no_title']}、"
          f"无价格 {report['drop_no_price']}、越界 {report['drop_out_of_range']}、"
          f"重复 {report['drop_dup_sku']}；无品牌 {report['no_brand']}")
    print(f"      热度口径：评价数 {report['heat_eval']}、销量 {report['heat_sold']}、"
          f"缺失 {report['heat_none']}")
    print(f"      成色：全新 {report['new']}、二手 {report['used']}"
          f"（品牌/系列/CPU 聚合只算全新）")

    print("[3/4] 入库")
    db.init_schema()
    n = db.upsert_items(df, fetched_at)
    print(f"      写入 {n} 行（sku 唯一键幂等）")

    print("[4/4] 聚合与出图")
    stats = db.query_stats()
    charts = {
        "scatter": analyze.render_price_comment_scatter(stats["items"]),
        "brand_bar": analyze.render_brand_bar(stats["by_brand"]),
        "ram_pie": analyze.render_ram_pie(stats["items"]),
        "value_top": analyze.render_value_top(stats["items"]),
    }
    for k, v in charts.items():
        print(f"      {k}: {v or '（数据不足，跳过）'}")

    # 离线化是否真的成功，必须写进 result.json：图表断网白屏是交付事故
    offline = chart_export.offline_status(config.OUTPUT_DIR)
    if not offline["offline_ready"]:
        print(f"      [警告] 离线化失败，HTML 将依赖 CDN：{offline['cdn_dependent'] or '缺少 assets/echarts.min.js'}")

    result = {
        "generated_at": fetched_at,
        "clean_report": report,
        "offline_ready": offline["offline_ready"], "offline": offline,
        "by_brand": stats["by_brand"].to_dict("records"),
        "by_series": stats["by_series"].to_dict("records"),
        "by_cpu": stats["by_cpu"].to_dict("records"),
        "by_condition": stats["by_condition"].to_dict("records"),
        "item_count": int(len(stats["items"])),
        "charts": charts,
    }
    out = config.OUTPUT_DIR / "result.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果已写 {out}")
    return result


if __name__ == "__main__":
    run_once(offline="--offline" in sys.argv)

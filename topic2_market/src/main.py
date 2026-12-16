"""
[INPUT]: 依赖 fetcher/db/clean/analyze 四个同目录模块
[OUTPUT]: 导出 run_once(categories, provinces, max_pages) 完成采集→清洗→入库→出图，并可作为脚本运行
[POS]: topic2_market 的编排入口。品类×省份的组合在此展开，各层保持无状态
[PROTOCOL]: 更新本头后同步检查 topic2_market/CLAUDE.md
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

# 默认采集组合：苹果在三个主产区 + 全国口径
DEFAULT_JOBS = [
    ("苹果", "全国", 0, 6),
    ("苹果", "山东", 15, 3),
    ("苹果", "河南", 16, 2),
    ("苹果", "河北", 3, 2),
]


def run_once(jobs=None, max_pages: int | None = None) -> dict:
    jobs = jobs or DEFAULT_JOBS
    fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    all_rows: list[dict] = []

    print(f"[1/4] 采集 {len(jobs)} 个组合")
    for cat_name, prov_name, prov_id, pages in jobs:
        cat_id = config.CATEGORIES[cat_name]
        limit = max_pages or pages
        print(f"  {cat_name} / {prov_name}（cat={cat_id} prov={prov_id} 最多 {limit} 页）")
        rows = fetcher.crawl(cat_name, cat_id, prov_name, prov_id, max_pages=limit)
        all_rows.extend(rows)
        print(f"    小计 {len(rows)} 条")

    print(f"\n[2/4] 清洗（原始 {len(all_rows)} 条）")
    df, report = clean.clean(all_rows)
    print(f"      有效 {report['clean']} 条；"
          f"无价格 {report['drop_no_price']}、单位未知 {report['drop_unknown_unit']}、"
          f"越界 {report['drop_out_of_range']}、日期坏 {report.get('drop_bad_date', 0)}；"
          f"斤→公斤换算 {report['converted']} 条")

    print("[3/4] 入库")
    db.init_schema()
    n = db.upsert_quotes(df, fetched_at)
    print(f"      写入 market_quote {n} 行（唯一键幂等）")

    print("[4/4] 聚合与出图")
    stats = db.query_stats()
    charts = {
        "prov_bar": analyze.render_prov_bar(stats["by_prov"]),
        "price_box": analyze.render_price_box(stats["all_prices"]),
        "city_top": analyze.render_city_top(stats["by_city"]),
        "dist_table": analyze.render_dist_table(stats["all_prices"]),
        "dist_pie": analyze.render_dist_pie(stats["all_prices"]),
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
        "by_prov": stats["by_prov"].to_dict("records"),
        "by_product": stats["by_product"].to_dict("records"),
        "by_city_top": stats["by_city"].head(15).to_dict("records"),
        "charts": charts,
    }
    out = config.OUTPUT_DIR / "result.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n===== 地域差异结论 =====")
    if not stats["by_prov"].empty:
        top = stats["by_prov"].iloc[0]
        bottom = stats["by_prov"].iloc[-1]
        print(f"最高：{top['省份']} 均价 {top['均价']} 元/公斤（{top['条数']} 条）")
        print(f"最低：{bottom['省份']} 均价 {bottom['均价']} 元/公斤（{bottom['条数']} 条）")
        if bottom["均价"]:
            print(f"价差倍数：{round(top['均价'] / bottom['均价'], 2)} 倍")
    print(f"结果已写 {out}")
    return result


if __name__ == "__main__":
    run_once()

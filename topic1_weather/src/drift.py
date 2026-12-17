"""
[INPUT]: 依赖 db.get_engine() 读 forecast_history；依赖 pyecharts 的 Line；依赖 common/chart_export 做离线化
[OUTPUT]: 导出 load_history()、build_drift(history)、render_drift_chart(drift, history)、
          summarize(drift)、analyze() 一键分析并出图
[POS]: topic1_weather 的预报漂移分析层。它回答"同一目标日的预报，隔天有没有改口"——
       这是 forecast_daily 那张覆盖写的快照表永远回答不了的问题，必须读 forecast_history。
       只读数据，不写库、不联网。
[PROTOCOL]: 更新本头后同步检查 topic1_weather/CLAUDE.md
"""

import sys
from pathlib import Path

import pandas as pd
from pyecharts import options as opts
from pyecharts.charts import Line
from sqlalchemy import text

import config
import db

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "common"))
from chart_export import render_offline      # noqa: E402


# ============================================================
# 读数据
# ============================================================

def load_history(station: str = config.STATION_ID) -> pd.DataFrame:
    """读出全部历史预报，按采集时次、目标日排序。

    返回空 DataFrame 也要带列名——调用方靠 columns 判断"有没有数据"，
    返回一个没有列的裸 DataFrame 会让下游在 df["x"] 处抛 KeyError。

    fetched_date 是采集时次（YYYY-MM-DD HH:MM），另外派生两列：
      fetch_day  —— 采集日（YYYY-MM-DD），判断"够不够两天数据"用它
      slot_label —— 展示用的时次标签，同一天两次采集要能区分开
    """
    cols = ["forecast_date", "fetched_date", "fetch_day", "lead_days", "high_temp",
            "low_temp", "day_text", "night_text", "source"]
    with db.get_engine().connect() as conn:
        rows = conn.execute(text("""
            SELECT forecast_date, fetched_date, lead_days,
                   high_temp, low_temp, day_text, night_text,
                   COALESCE(source, 'live') AS source
            FROM forecast_history
            WHERE station_id = :station
            ORDER BY fetched_date, forecast_date
        """), {"station": station}).mappings().all()
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame([dict(r) for r in rows], columns=cols)
    # 兼容旧数据：若 fetched_date 只有日期（迁移没跑到的库），fetch_day 取它自己
    df["fetch_day"] = df["fetched_date"].str.slice(0, 10)
    return df


# ============================================================
# 漂移计算
# ============================================================

def build_drift(history: pd.DataFrame) -> dict:
    """计算预报漂移。返回结构化结果，供出图、汇总与写 result.json。

    "漂移"的定义：同一个 forecast_date，在不同采集时次上的预报不一样。
    这正是"我们 12-16 预报 12-18 是小雪，12-17 改成中雪了吗"要回答的问题。

    两个门槛分开判，含义不同：
      fetch_days —— 采集**日**数量，少于 DRIFT_MIN_FETCH_DAYS 就降级。
                    这是"跨天"的口径：同一天内两次采集的差异是日内抖动，
                    不是"隔天改口"，不能算作漂移分析有数据。
      slots      —— 采集**时次**数量，出图按它分组，同一天两次采集各一条线。

    数据量不足时优雅降级：只有一个采集日就无从比较，返回
    {"ready": False, "reason": ...}，不抛异常、不出图。
    """
    empty = {
        "ready": False, "reason": "", "fetch_days": [], "fetch_slots": [],
        "sources": {"live": 0, "demo": 0, "demo_slots": [], "has_demo": False},
        "targets": [], "changed_targets": [], "temp_shifts": [],
        "weather_changes": [], "summary": {},
    }
    if history.empty:
        empty["reason"] = "forecast_history 为空，还没有任何采集记录"
        return empty

    fetch_days = sorted(history["fetch_day"].dropna().unique().tolist())
    fetch_slots = sorted(history["fetched_date"].dropna().unique().tolist())
    if len(fetch_days) < config.DRIFT_MIN_FETCH_DAYS:
        empty["reason"] = (f"只有 {len(fetch_days)} 个采集日（{', '.join(fetch_days)}），"
                           f"漂移分析至少需要 {config.DRIFT_MIN_FETCH_DAYS} 个采集日。"
                           f"当前有 {len(fetch_slots)} 个采集时次，"
                           f"同一天内的多次采集算日内抖动，不算跨天改口")
        empty["fetch_days"] = fetch_days
        empty["fetch_slots"] = fetch_slots
        return empty

    targets, changed, temp_shifts, weather_changes = [], [], [], []

    for fdate, grp in history.groupby("forecast_date", sort=True):
        grp = grp.sort_values("fetched_date")
        versions = []
        for _, r in grp.iterrows():
            versions.append({
                "fetched_date": r["fetched_date"],
                "fetch_day": r["fetch_day"],
                "source": r.get("source") or "live",
                "lead_days": None if pd.isna(r["lead_days"]) else int(r["lead_days"]),
                "high": None if pd.isna(r["high_temp"]) else float(r["high_temp"]),
                "low": None if pd.isna(r["low_temp"]) else float(r["low_temp"]),
                "day_text": r["day_text"] if pd.notna(r["day_text"]) else None,
                "night_text": r["night_text"] if pd.notna(r["night_text"]) else None,
            })

        # 逐版本与上一版本比较，记录每一处"改口"
        deltas = []
        for prev, cur in zip(versions, versions[1:]):
            d_high = _delta(prev["high"], cur["high"])
            d_low = _delta(prev["low"], cur["low"])
            text_changed = (prev["day_text"] != cur["day_text"]
                            or prev["night_text"] != cur["night_text"])
            # 温差 0 也算"没有变化"。原先只判 None 会把 6℃→6℃ 当成改口，
            # 让每个目标日都进 changed_targets，汇总里的"几个目标日被改过"就失去意义。
            temp_moved = (d_high not in (None, 0)) or (d_low not in (None, 0))
            if not temp_moved and not text_changed:
                continue
            item = {
                "forecast_date": fdate,
                "from_fetched": prev["fetched_date"],
                "to_fetched": cur["fetched_date"],
                "high_from": prev["high"], "high_to": cur["high"], "high_delta": d_high,
                "low_from": prev["low"], "low_to": cur["low"], "low_delta": d_low,
                "text_from": prev["day_text"], "text_to": cur["day_text"],
                "night_from": prev["night_text"], "night_to": cur["night_text"],
                "text_changed": text_changed,
            }
            deltas.append(item)
            if d_high is not None and abs(d_high) >= config.DRIFT_MIN_TEMP_DELTA:
                temp_shifts.append({**item, "field": "最高温", "delta": d_high})
            if d_low is not None and abs(d_low) >= config.DRIFT_MIN_TEMP_DELTA:
                temp_shifts.append({**item, "field": "最低温", "delta": d_low})
            if text_changed:
                weather_changes.append(item)

        first, last = versions[0], versions[-1]
        entry = {
            "forecast_date": fdate,
            "versions": versions,
            "n_versions": len(versions),
            "high_first": first["high"], "high_last": last["high"],
            "low_first": first["low"], "low_last": last["low"],
            "text_first": first["day_text"], "text_last": last["day_text"],
            "night_first": first["night_text"], "night_last": last["night_text"],
            "total_high_shift": _delta(first["high"], last["high"]),
            "total_low_shift": _delta(first["low"], last["low"]),
            # 判定与显示用同一口径：白天 + 夜间任一变了才算天气改口。
            # 原先判定看两个字段、entry 只记白天，出现"夜间改了但显示没变"的矛盾。
            "text_changed": (first["day_text"] != last["day_text"]
                             or first["night_text"] != last["night_text"]),
            "deltas": deltas,
        }
        targets.append(entry)
        if deltas:
            changed.append(entry)

    return {
        "ready": True,
        "reason": "",
        "fetch_days": fetch_days,
        "fetch_slots": fetch_slots,
        "sources": _count_sources(history),
        "targets": targets,
        "changed_targets": changed,
        "temp_shifts": temp_shifts,
        "weather_changes": weather_changes,
        "summary": _summarize(fetch_days, fetch_slots, targets, changed,
                              temp_shifts, weather_changes),
    }


def _count_sources(history: pd.DataFrame) -> dict:
    """按 source 统计采集时次，用于在结果里声明演示数据占比。

    为什么要统计：seed_drift_demo.py 注入的历史是**演示数据**，不是真实采集。
    报告与答辩时必须能说清"这 3 个时次里有 2 个是演示的"。
    结果里只给数字，不隐藏；隐藏演示数据等于伪造实验记录。
    """
    if history.empty or "source" not in history.columns:
        return {"live": 0, "demo": 0, "demo_slots": [], "has_demo": False}
    slots = (history.groupby("source")["fetched_date"]
             .apply(lambda s: sorted(s.dropna().unique().tolist())).to_dict())
    demo_slots = slots.get("demo", [])
    return {
        "live": len(slots.get("live", [])),
        "demo": len(demo_slots),
        "demo_slots": demo_slots,
        "has_demo": bool(demo_slots),
    }


def _delta(a, b):
    """两个可能为 None 的温度之差。任一侧缺失就返回 None，绝不用 0 顶替——
    None→0 会造出"温差 10℃"这种假漂移，这正是 advice.py 里同类 bug 的成因。"""
    if a is None or b is None:
        return None
    return round(b - a, 1)


def _describe_change(item: dict) -> str:
    """把一次天气改口压成一句话。白天与夜间分开写，缺哪个写哪个，
    绝不合并——"白天阴、夜间转多云"写成"阴→多云"会把夜间信息丢掉。"""
    day = f"白天 {item['text_from']}→{item['text_to']}" \
        if item["text_from"] != item["text_to"] else ""
    night = f"夜间 {item['night_from']}→{item['night_to']}" \
        if item["night_from"] != item["night_to"] else ""
    return "；".join(p for p in (day, night) if p)


def _summarize(fetch_days, fetch_slots, targets, changed, temp_shifts,
               weather_changes) -> dict:
    """把漂移压成几句能直接念出来的结论。"""
    if not targets:
        return {"headline": "无可分析的目标日", "max_temp_shift": None, "n_changed": 0}
    biggest = None
    for s in temp_shifts:
        if biggest is None or abs(s["delta"]) > abs(biggest["delta"]):
            biggest = s
    parts = [f"{len(fetch_days)} 个采集日 {len(fetch_slots)} 个时次，"
             f"覆盖 {len(targets)} 个目标日"]
    if changed:
        parts.append(f"{len(changed)} 个目标日的预报被改过")
    else:
        parts.append("预报未发生改口")
    if weather_changes:
        w = weather_changes[-1]
        parts.append(f"最近一次天气现象改口：{w['forecast_date']} "
                     f"{_describe_change(w)}（{w['to_fetched']} 改）")
    if biggest:
        parts.append(f"最大温度修正：{biggest['forecast_date']} {biggest['field']} "
                     f"{biggest['high_from'] if biggest['field'] == '最高温' else biggest['low_from']}"
                     f"→{biggest['high_to'] if biggest['field'] == '最高温' else biggest['low_to']}℃")
    return {
        "headline": "；".join(parts),
        "max_temp_shift": biggest["delta"] if biggest else None,
        "n_changed": len(changed),
        "n_weather_changes": len(weather_changes),
    }


# ============================================================
# 出图
# ============================================================

def render_drift_chart(drift: dict, history: pd.DataFrame) -> str | None:
    """预报漂移折线：X 轴是目标日，每条线是一个采集时次，看同一目标日的预报怎么变。

    为什么这样画：漂移的本质是"同一个 X 值（目标日）上有多条 Y 值（不同时次的预报）"。
    折线按采集时次分组，两条线的间距就是漂移量，一眼能看出预报是收敛还是发散。

    按 fetched_date（时次）分组而不是按 fetch_day（采集日）：
    同一天 07:00 与 19:00 两次采集是两个独立的预报版本，合并成一条线会把
    "傍晚改口"这件事藏进同一条线里，图上就看不出来了。
    """
    if not drift.get("ready"):
        return None
    if history.empty:
        return None

    line = Line(init_opts=opts.InitOpts(width="1000px", height="460px"))
    dates = sorted(history["forecast_date"].dropna().unique().tolist())
    line.add_xaxis(dates)

    slots = sorted(history["fetched_date"].dropna().unique().tolist())
    for fslot in slots:
        grp = history[history["fetched_date"] == fslot]
        m = grp.set_index("forecast_date")
        highs = [None if d not in m.index or pd.isna(m.loc[d, "high_temp"])
                 else float(m.loc[d, "high_temp"]) for d in dates]
        line.add_yaxis(
            f"{fslot} 预报", highs, is_smooth=True,
            is_connect_nones=True,          # 某个目标日当天没报也要把线连上
            label_opts=opts.LabelOpts(is_show=False),
        )

    line.set_global_opts(
        title_opts=opts.TitleOpts(
            title="预报漂移：同一目标日的最高温预报演进",
            subtitle=f"{len(drift['fetch_days'])} 个采集日 {len(slots)} 个时次 · "
                     f"线间距即改口幅度"),
        yaxis_opts=opts.AxisOpts(name="最高气温 ℃",
                                 splitline_opts=opts.SplitLineOpts(is_show=True)),
        xaxis_opts=opts.AxisOpts(name="被预报的目标日"),
        tooltip_opts=opts.TooltipOpts(trigger="axis"),
        legend_opts=opts.LegendOpts(pos_top="6%"),
    )
    return render_offline(line, config.OUTPUT_DIR, "forecast_drift.html")


def analyze(station: str = config.STATION_ID) -> dict:
    """一键：读历史 → 算漂移 → 出图。返回可直接并进 result.json 的 dict。

    数据不足时返回 ready=False 且 chart 为 None，主流程照常走完，
    不会因为"只有一次采集"就整个 pipeline 失败。
    """
    history = load_history(station)
    drift = build_drift(history)
    chart = render_drift_chart(drift, history) if drift["ready"] else None
    return {
        "ready": drift["ready"],
        "reason": drift["reason"],
        "fetch_days": drift["fetch_days"],
        "fetch_slots": drift["fetch_slots"],
        "sources": drift.get("sources") or {},
        "n_targets": len(drift.get("targets") or []),
        "n_changed": drift["summary"].get("n_changed", 0),
        "summary": drift["summary"],
        "changed_targets": drift.get("changed_targets") or [],
        "weather_changes": drift.get("weather_changes") or [],
        "chart": chart,
    }

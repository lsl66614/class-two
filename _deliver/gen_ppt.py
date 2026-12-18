"""
[INPUT]: 依赖 python-pptx 与模板 04《数据采集课程设计》汇报PPT-模板.pptx；依赖 charts/*.png 图表截图
[OUTPUT]: 生成《数据采集》课程设计汇报PPT.docx 的成品 pptx（15 页，保留模板版式）
[POS]: 交付物生成脚本。只替换模板的文字与插图，不改模板版式、配色与母版
[PROTOCOL]: 更新本头后同步检查 ../CLAUDE.md
"""

import copy
import shutil
import sys
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.util import Cm, Pt

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stats import collect          # 交付数字单一事实源，禁止再写死


def _total_charts() -> int:
    """三个课题 output/ 目录里 HTML 图的总和。stats.py 的 charts 就是这么数的。"""
    return sum(c["charts"] for c in collect().values())

HERE = Path(__file__).resolve().parent
# 模板放在项目内固定位置，不再指向系统 Temp——Temp 会被清理，模板丢了整份 PPT 生成不了
TEMPLATE = HERE / "templates" / "04《数据采集课程设计》汇报PPT-模板.pptx"
CHARTS = HERE / "charts"
OUT = HERE / "《数据采集》课程设计汇报.pptx"

NAVY = RGBColor(0x00, 0x20, 0x60)      # 模板主色，与标题一致
GREY = RGBColor(0x40, 0x40, 0x40)
FONT = "微软雅黑"

# 表格配色：跟模板的蓝色标题栏成套，不沿用模板表格的绿色
TBL_HEAD_BG = "1F6FA8"     # 表头深蓝
TBL_HEAD_FG = RGBColor(0xFF, 0xFF, 0xFF)
TBL_ROW_BG = "EAF2F8"      # 浅蓝隔行
TBL_ROW_BG2 = "FFFFFF"
TBL_LINE = "9CC3D8"


# ============================================================
# 基础工具
# ============================================================

def find(slide, name):
    for sh in slide.shapes:
        if sh.name == name:
            return sh
    return None


def set_text(shape, lines, size=24, bold=False, color=None, space_after=8,
             font=FONT, align=None):
    """把 shape 的文字整体替换成 lines（每项一段）。保留段落级的字体设置。"""
    tf = shape.text_frame
    tf.word_wrap = True
    # 清空多余段落，只留第一段
    for p in list(tf.paragraphs)[1:]:
        p._p.getparent().remove(p._p)
    first = tf.paragraphs[0]

    for i, line in enumerate(lines):
        p = first if i == 0 else tf.add_paragraph()
        # 清空该段所有 run
        for r in list(p.runs):
            r._r.getparent().remove(r._r)
        p.space_after = Pt(space_after)
        if align is not None:
            p.alignment = align
        # 支持 "**加粗**普通文字" 的粗体前缀写法
        if isinstance(line, tuple):
            txt, is_bold, col = line
        else:
            txt, is_bold, col = line, bold, color
        run = p.add_run()
        run.text = txt
        run.font.name = font
        run.font.size = Pt(size)
        run.font.bold = is_bold
        if col is not None:
            run.font.color.rgb = col


def add_bullets(slide, left, top, width, height, items, size=18, color=GREY,
                line_space=1.25, space_after=10):
    """加项目符号文本框。

    items 每项可以是 str，或 (标题, 说明) 二元组——后者把标题加粗。
    段落设悬挂缩进（marL + 负 indent），换行文字才会对齐到项目符号右侧；
    不设时 PowerPoint 让回行贴到文本框最左边，长句看起来像段落被折断。
    space_after 与 size 一起决定整块文字的纵向占位：条目少的页面靠这两个值撑满版面。
    """
    box = slide.shapes.add_textbox(left, top, width, height)
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = None

    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(space_after)
        p.line_spacing = line_space
        pPr = p._pPr if p._pPr is not None else p._p.get_or_add_pPr()
        # 悬挂缩进：marL 是整段左边界，indent 是首行相对 marL 的偏移（负值=悬挂）
        pPr.set("marL", str(int(Cm(0.55))))
        pPr.set("indent", str(-int(Cm(0.55))))
        # 项目符号
        bu = pPr.makeelement(
            "{http://schemas.openxmlformats.org/drawingml/2006/main}buChar",
            {"char": "▪"})
        pPr.append(bu)

        if isinstance(item, tuple):
            head, desc = item
            r1 = p.add_run()
            r1.text = head
            r1.font.name = FONT
            r1.font.size = Pt(size)
            r1.font.bold = True
            r1.font.color.rgb = NAVY
            if desc:
                r2 = p.add_run()
                r2.text = desc
                r2.font.name = FONT
                r2.font.size = Pt(size)
                r2.font.color.rgb = color
        else:
            r = p.add_run()
            r.text = item
            r.font.name = FONT
            r.font.size = Pt(size)
            r.font.color.rgb = color
    return box


def add_picture_fit(slide, png: Path, left, top, max_w, max_h):
    """等比缩放到 max_w × max_h 框内，居中，绝不超出框。

    只用 min() 算一个缩放比，宽高同时乘同一个比值，图片不变形。
    早期版本用 max() 再分别截断宽高，会把宽扁的图表压成方块，
    柱子被纵向拉伸、底部刻度被切掉——这是填充率换来的变形，不能要。
    """
    from PIL import Image
    with Image.open(png) as im:
        iw, ih = im.size
    ratio = min(max_w / iw, max_h / ih)
    w, h = int(iw * ratio), int(ih * ratio)
    x = left + (max_w - w) // 2
    y = top + (max_h - h) // 2
    return slide.shapes.add_picture(str(png), x, y, w, h)


def caption(slide, left, top, width, text, size=13):
    box = slide.shapes.add_textbox(left, top, width, Cm(0.9))
    tf = box.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = text
    r.font.name = FONT
    r.font.size = Pt(size)
    r.font.color.rgb = RGBColor(0x80, 0x80, 0x80)
    return box


def clear_shapes(slide, keep_names=()):
    """删掉指定页上除保留项以外的全部形状（用于重排一页）。"""
    for sh in list(slide.shapes):
        if sh.name not in keep_names:
            sh._element.getparent().remove(sh._element)


# ============================================================
# 各页内容
# ============================================================

def build():
    prs = Presentation(str(TEMPLATE))
    S = prs.slides

    # ---------- slide 1 封面 ----------
    s = S[0]
    set_text(find(s, "矩形 11"), ["《数据采集》课程设计汇报"], size=40, bold=True)
    set_text(find(s, "矩形 1"), ["二〇二六年十二月"], size=20, bold=True)
    for sub in find(s, "组合 2").shapes:
        if sub.has_text_frame and "***" in sub.text_frame.text:
            set_text(sub, ["三类数据源采集与预处理系统的设计与实现"], size=30, bold=True)

    tbl = find(s, "表格 2").table
    # 模板是 7 行 4 列：第 0 行表头，1-5 行组员，第 6 行指导教师
    hdr = ["项目组成员：", "学号", "姓名", "班级"]
    for c, t in enumerate(hdr):
        tbl.cell(0, c).text = t
    for r in range(1, 6):
        tbl.cell(r, 0).text = ""
        tbl.cell(r, 1).text = ""
        tbl.cell(r, 2).text = ""
        tbl.cell(r, 3).text = ""
    tbl.cell(6, 0).text = "指导教师："
    tbl.cell(6, 1).text = "李伟朋、冯凯、朱双龙"
    tbl.cell(6, 2).text = ""
    tbl.cell(6, 3).text = ""
    for r in range(7):
        for c in range(4):
            for p in tbl.cell(r, c).text_frame.paragraphs:
                for run in p.runs:
                    run.font.name = FONT
                    run.font.size = Pt(14)

    # ---------- slide 2 汇报提纲 ----------
    s = S[1]
    set_text(find(s, "文本框 1"), [
        "一、课程设计目的与意义",
        "二、课程设计内容与环境",
        "三、项目实施过程",
        "四、项目分工与完成情况",
        "五、课程设计总结及收获",
    ], size=28, bold=True, color=NAVY, space_after=22)

    # ---------- slide 3 一、目的与意义 ----------
    s = S[2]
    set_text(find(s, "文本框 1"), ["一、课程设计目的与意义"], size=36, bold=True)
    sh = find(s, "文本框 2")
    set_text(sh, [], size=24)
    sh._element.getparent().remove(sh._element)
    add_bullets(s, Cm(2.51), Cm(3.0), Cm(28.8), Cm(6.4), [
        ("课程定位　", "数据科学与大数据技术专业的专业实践课程，前接 Python 程序设计，后续为数据库与数据清洗"),
        ("技术掌握　", "理解 HTTP 请求与响应，掌握静态页面解析与动态渲染抓取两条技术路线"),
        ("工程能力　", "把采集、清洗、存储、分析拆成独立层次，换数据源只改一层"),
        ("问题定位　", "页面改版、接口失效、限流封禁、编码混乱——先识别现象，再判断原因，最后选对策"),
    ], size=18)

    # ---------- slide 4 二、内容与环境 ----------
    s = S[3]
    set_text(find(s, "文本框 1"), ["二、课程设计内容与环境"], size=36, bold=True)
    sh = find(s, "文本框 2")
    set_text(sh, [], size=24)
    sh._element.getparent().remove(sh._element)

    # 这一页是纯文字页：两组各 3 条，靠 space_after 撑开纵向节奏，铺满 2.8~17cm。
    # 不放图表——两个小图各只有 5cm 高，数字看不清，反而是噪声。
    # 真实图表在「目的」「实施过程」「系统设计」「系统实现」「总结」五页已展示 8 张，
    # 12 张图表的全量清单在报告与 output/ 目录里。
    # 字号 17 是这一页的上限：再大一条就要折两行，折行后与下一组标题打架。
    set_text(s.shapes.add_textbox(Cm(2.51), Cm(2.8), Cm(28.8), Cm(1.0)),
             ["（一）课程设计内容"], size=22, bold=True, color=NAVY)
    _s = collect()      # 数字来自 stats.py，随库实时更新，禁止写死
    add_bullets(s, Cm(2.51), Cm(3.85), Cm(28.8), Cm(6.2), [
        ("课题一 城市天气与出行建议　",
         f"中国气象局 {_s['课题一']['forecast_days']} 天预报 + {_s['课题一']['observations']} 条实时观测 → {_s['课题一']['charts']} 张图 + 逐日出行建议"),
        ("课题二 农产品价格与地域差异　",
         f"惠农网 {_s['课题二']['rows']} 条报价（苹果 + 土豆，{_s['课题二']['provinces']} 省）→ 省份均价 + 价格区间分布表"),
        ("课题三 电商商品比价与监控　",
         f"京东 {_s['课题三']['rows']} 条笔记本商品（{_s['课题三']['brands']} 品牌）→ 价格-热度散点 + 高性价比排行"),
    ], size=17, line_space=1.3, space_after=36)

    set_text(s.shapes.add_textbox(Cm(2.51), Cm(10.1), Cm(28.8), Cm(1.0)),
             ["（二）课程设计环境"], size=22, bold=True, color=NAVY)
    add_bullets(s, Cm(2.51), Cm(11.15), Cm(28.8), Cm(6.2), [
        ("运行环境　", "Windows 11 · Python 3.12.12 · SQLite + SQLAlchemy · pyecharts 2.1.0"),
        ("主要依赖　", "requests · BeautifulSoup4 · pandas · APScheduler 3.11.3 · tenacity · playwright-cli"),
        ("关键处理　", f"{_total_charts()} 张图表全部离线可开（echarts.js 本地化），拷到答辩机双击即显"),
    ], size=17, line_space=1.3, space_after=36)

    # ---------- slide 5 三、实施过程（目录页） ----------
    s = S[4]
    set_text(find(s, "文本框 1"), ["三、项目实施过程"], size=36, bold=True)
    sh5 = find(s, "文本框 2")
    sh5.top = Cm(2.9)
    sh5.height = Cm(7.2)
    set_text(sh5, [
        "（一）项目计划　　12-15 启动 → 12-17 采集 → 12-21 调度 → 12-26 提交",
        "（二）需求分析　　三个课题的用户画像与功能 / 非功能需求",
        "（三）系统设计　　六层分层架构 · 业务流程 · 数据结构 · 界面布局",
        f"（四）系统实现　　采集 / 清洗 / 存储 / 分析四层代码 + {_total_charts()} 张图表",
    ], size=21, bold=True, color=NAVY, space_after=16)

    # ---------- slide 6 （一）项目计划 ----------
    s = S[5]
    set_text(find(s, "矩形 4"), ["（一）项目计划"], size=36, bold=True)
    sh = find(s, "文本框 1")
    set_text(sh, [], size=24)
    sh._element.getparent().remove(sh._element)

    stages = [
        ("启动与计划", "12-15", "解读方案、划分模块边界、装环境", "技术选型与目录规划"),
        ("数据源勘察", "12-16", "逐个探测三个站点的可用端点与限速边界", "端点可用性结论"),
        ("采集实现", "12-17", "三个课题的 fetcher 与 clean 层", "可采集、可清洗"),
        ("存储与去重", "12-17", "设计表结构，实现幂等 upsert", "可入库、可重跑"),
        ("可视化", "12-18", "实现分析层，图表离线化", f"{_total_charts()} 张图表"),
        ("调度与完善", "12-21", "补 APScheduler、箱线图改为按省份分组", "功能完整"),
        ("文档与汇报", "12-23~26", "报告、PPT、预汇报、录屏", "全套交付材料"),
    ]
    tbl_shape = s.shapes.add_table(len(stages) + 1, 4, Cm(2.51), Cm(3.3),
                                   Cm(28.8), Cm(1.2))
    tbl = tbl_shape.table
    for w, c in zip([4.2, 3.2, 12.0, 9.4], range(4)):
        tbl.columns[c].width = Cm(w)
    for c, t in enumerate(["阶段", "时间", "主要工作", "产出"]):
        cell = tbl.cell(0, c)
        cell.text = t
    for r, row in enumerate(stages, 1):
        for c, t in enumerate(row):
            tbl.cell(r, c).text = t
    # 行高显式给定：模板默认行高只够单行，8 行表放在 16:9 页面上
    # 会缩在上半页、下面空一大片。表头 1.6cm + 每行 1.95cm 正好铺满正文区。
    tbl.rows[0].height = Cm(1.6)
    for r in range(1, len(stages) + 1):
        tbl.rows[r].height = Cm(1.95)
    _style_table(tbl, header_size=16, body_size=15)

    # ---------- slide 7 （二）需求分析 ----------
    s = S[6]
    set_text(find(s, "矩形 4"), ["（二）需求分析"], size=36, bold=True)
    sh = find(s, "文本框 1")
    set_text(sh, [], size=24)
    sh._element.getparent().remove(sh._element)

    # 四个小节：三个课题的用户画像 + 非功能需求。每节标题 0.85cm，正文 2.6cm，
    # 节间距 0.25cm —— 2.55 起排到 17.1cm，正好填满正文区。
    blocks = [
        ("课题一　用户是郑州通勤的人：哪天适合出门、哪天要带伞、哪天路面结冰", [
            "取到 7 天逐日预报与实时观测、官方预警",
            "按固定规则把天气条件翻译成可执行建议",
            "每天固定时间自动更新，不需人工干预",
        ]),
        ("课题二　用户是行情采购方：同样一斤苹果，哪个省贵、我的报价在什么位置", [
            "按品类 × 省份组合翻页采集",
            "把「元/斤」「元/公斤」统一到同一口径",
            "按省 / 市 / 品种三维度聚合均价与价格分布",
        ]),
        ("课题三　用户是购机决策者：这台值不值、贵的是不是就一定好", [
            "按关键词翻页采集商品、价格、评价数与内存等参数",
            "把「拯救者」「小新」等系列别名归并到厂商",
            "用价格与热度双中位数筛出高性价比机型",
        ]),
        ("非功能需求　界面友好 · 可扩展 · 操作便捷 · 合规采集", [
            "图表离线可开，换机演示不出问题",
            "换数据源只改 fetcher 一层，其余五层不动",
            "控制请求频率，遵守站点展示限制，不采隐私数据",
        ]),
    ]
    top = 2.55
    for head, bullets in blocks:
        set_text(s.shapes.add_textbox(Cm(2.51), Cm(top), Cm(28.8), Cm(0.85)),
                 [head], size=18, bold=True, color=NAVY)
        add_bullets(s, Cm(2.51), Cm(top + 0.85), Cm(28.8), Cm(2.6), bullets,
                    size=15, line_space=1.15)
        top += 3.7

    # ---------- slide 8 （三）系统设计 ----------
    s = S[7]
    set_text(find(s, "矩形 4"), ["（三）系统设计"], size=36, bold=True)
    sh = find(s, "文本框 1")
    set_text(sh, [], size=24)
    sh._element.getparent().remove(sh._element)

    set_text(s.shapes.add_textbox(Cm(2.51), Cm(2.7), Cm(28.8), Cm(1.0)),
             ["1. 功能结构设计 —— 三个课题共用同一套六层架构"], size=20, bold=True, color=NAVY)

    layers = [
        ("config.py", "配置中枢：URL、选择器、DSN、限速、阈值", "唯一可改常量处"),
        ("fetcher.py", "采集层：只负责把数据拿回来，不裁剪字段", "页面变了改这里"),
        ("clean.py", "清洗层：单位换算、异常剔除、字段拆分", "产出规整表"),
        ("db.py", "存储层：DDL 与幂等写入", "上层不写 SQL"),
        ("advice.py / analyze.py", "分析与可视化层：规则、图表", "只读数据"),
        ("main.py", "编排层：按序串联各层", "不含业务细节"),
    ]
    tbl_shape = s.shapes.add_table(len(layers) + 1, 3, Cm(2.51), Cm(3.7),
                                   Cm(28.8), Cm(1.2))
    tbl = tbl_shape.table
    for w, c in zip([7.4, 13.4, 8.0], range(3)):
        tbl.columns[c].width = Cm(w)
    for c, t in enumerate(["层", "职责", "设计依据"]):
        tbl.cell(0, c).text = t
    for r, row in enumerate(layers, 1):
        for c, t in enumerate(row):
            tbl.cell(r, c).text = t
    # 行高钉死：默认行高只有 0.17cm，表格会缩成一条、下方留大片空白
    tbl.rows[0].height = Cm(1.25)
    for r in range(1, len(layers) + 1):
        tbl.rows[r].height = Cm(1.15)
    _style_table(tbl, header_size=15, body_size=14)

    # 表格底边 = 3.7 + 1.25 + 6×1.15 = 11.85cm，文字从 12.3cm 起
    add_bullets(s, Cm(2.51), Cm(12.3), Cm(14.6), Cm(5.4), [
        ("分层依据「变化频率」　", "数据源变化最频繁 → 独立成 config；页面结构变化 → 隔离在 fetcher"),
        ("直接收益　", "换数据源只改 1 个文件；换数据库只改 DSN 一行"),
        ("数据结构　", "三课题各 1~2 张主表，幂等 upsert 保证重跑不增行"),
    ], size=14, line_space=1.15)

    # ---------- slide 9 （四）系统实现 ----------
    s = S[8]
    set_text(find(s, "矩形 4"), ["（四）系统实现"], size=36, bold=True)
    sh = find(s, "文本框 1")
    set_text(sh, [], size=24)
    sh._element.getparent().remove(sh._element)

    # 左栏三段，每段标题 0.75cm + 两条要点约 3.4cm，从 2.55 起每 4.9cm 一段
    sections = [
        ("1. 课题一：采集层", [
            "页面有 WAF，但其 JSON 接口不校验——接口才是稳定入口",
            "同一页面二次访问会被阻断，因此强制冷却 3 秒",
        ]),
        ("2. 课题二：清洗层", [
            "「元/斤」× 2 统一为「元/公斤」，原始值与换算值都留",
            "产地串无分隔（「云南昭通市」），用省份表前缀匹配",
        ]),
        ("3. 课题三：清洗层", [
            "「拯救者」「小新」是系列不是厂商——别名映射后再校验",
            "二手均价 2019 / 全新 5326，差 2.6 倍——聚合只统计全新",
        ]),
    ]
    top = 2.55
    for head, bullets in sections:
        set_text(s.shapes.add_textbox(Cm(2.51), Cm(top), Cm(14.0), Cm(0.75)),
                 [head], size=17, bold=True, color=NAVY)
        add_bullets(s, Cm(2.51), Cm(top + 0.75), Cm(14.0), Cm(3.4), bullets,
                    size=14, line_space=1.15)
        top += 4.9

    # ---------- slide 10 四、分工（第一张表：组长 / 副组长） ----------
    s = S[9]
    set_text(find(s, "文本框 1"), ["四、项目分工与完成情况"], size=36, bold=True)
    tbl = find(s, "表格 2").table
    rows = [
        ["1", "组长", "", "", "", "", "", "", ""],
        ["", "副组长", "", "", "", "", "", "", ""],
    ]
    for r, row in enumerate(rows, 1):
        for c, t in enumerate(row):
            tbl.cell(r, c).text = t
    # 模板行高不均（第 2 行 5.97cm、第 3 行 2.53cm），两行等高才像一张表
    tbl.rows[0].height = Cm(1.7)
    for r in range(1, 3):
        tbl.rows[r].height = Cm(6.6)
    _style_table(tbl, header_size=13, body_size=12)

    # ---------- slide 11 四、分工（第二张表：成员） ----------
    s = S[10]
    # 模板本页没有标题栏，补一条与本页前一张表同款的标题
    set_text(s.shapes.add_textbox(Cm(1.68), Cm(0.43), Cm(20.0), Cm(1.79)),
             ["四、项目分工与完成情况（续）"], size=36, bold=True)
    tbl = find(s, "表格 2").table
    for r in range(1, 4):
        for c in range(9):
            tbl.cell(r, c).text = ""
    # 模板第 4 行只有 0.49cm，装不下文字；三行等高
    # 表格顶边 3.47cm，页面高 19.05cm，可用 15cm：表头 1.7 + 3×4.3 = 14.6，底边 18.07 留 1cm
    tbl.rows[0].height = Cm(1.7)
    for r in range(1, 4):
        tbl.rows[r].height = Cm(4.3)
    _style_table(tbl, header_size=13, body_size=12)

    # ---------- slide 12 五、总结（一）难点 ----------
    s = S[11]
    set_text(find(s, "矩形 4"), ["五、课程设计总结及收获"], size=36, bold=True)
    sh = find(s, "文本框 1")
    set_text(sh, [], size=24)
    sh._element.getparent().remove(sh._element)

    set_text(s.shapes.add_textbox(Cm(2.51), Cm(2.55), Cm(28.8), Cm(0.9)),
             ["（一）难点问题 / 关键技术 / 优势与特色"], size=22, bold=True, color=NAVY)
    # 六条要点、字号 16：文字底边约 11.3cm，图从 11.8cm 起，留 0.5cm 间隙
    add_bullets(s, Cm(2.51), Cm(3.45), Cm(28.8), Cm(7.8), [
        ("难点一　接口比页面可靠　", "气象局网页有 WAF，但其 JSON 接口不校验，先看 Network 面板就能绕开"),
        ("难点二　站点的限制要认　", "惠农网声明 378 条但免费仅可见 5 页，这是展示限制不是抓取失败"),
        ("难点三　数据口径比数量重要　", "热度有评价数 / 销量 / 互动三口径，混用会让散点图纵轴失真"),
        ("难点四　旧选择器全废　", "京东改版为 React + CSS Modules，类名带哈希，只写属性锚点不写死哈希"),
        ("关键技术　", "带退避重试 + 请求冷却 · 单位归一 · 前缀匹配拆分 · 对数轴处理长尾 · 幂等 upsert"),
        ("优势与特色　", f"六层架构三课题共用 · 换源只改一层 · {_total_charts()} 张图全部离线可开 · 数据口径全程标注"),
    ], size=16, line_space=1.1)

    # ---------- slide 13 五、总结（二）团队体会 ----------
    s = S[12]
    set_text(find(s, "矩形 4"), ["五、课程设计总结及收获"], size=36, bold=True)
    sh = find(s, "文本框 1")
    set_text(sh, [], size=24)
    sh._element.getparent().remove(sh._element)

    set_text(s.shapes.add_textbox(Cm(2.51), Cm(2.7), Cm(28.8), Cm(1.0)),
             ["（二）团队体会与收获"], size=24, bold=True, color=NAVY)
    add_bullets(s, Cm(2.51), Cm(3.85), Cm(28.8), Cm(13.4), [
        ("最有价值的是判断顺序　", "拿不到数据：先看接口 → 再看限流 → 最后才怀疑解析"),
        ("数据怪时先查口径　", "先看口径统一了吗 → 再看样本有没有偏 → 最后才调图表样式"),
        ("抽象要趁早　", "图表离线化在三处重复后抽到 common，之后改一次三处同时生效"),
        ("交付物按别人环境设计　", "图表依赖本地化后才敢拷到答辩机，这在自己机器上永远发现不了"),
        ("诚实标注限制　", "课题三仅 11 条真实评价数、课题二受 5 页限制、课题一是纯阈值规则，都写进文档"),
        ("不足　", "评论数样本不足、省份样本不均、建议规则无个性化——这些是后续要补的"),
    ], size=19, line_space=1.3, space_after=24)

    # ---------- slide 14 五、总结（三）个人体会 ----------
    s = S[13]
    set_text(find(s, "矩形 4"), ["五、课程设计总结及收获"], size=36, bold=True)
    sh = find(s, "文本框 1")
    set_text(sh, [], size=24)
    sh._element.getparent().remove(sh._element)

    set_text(s.shapes.add_textbox(Cm(2.51), Cm(2.7), Cm(28.8), Cm(1.0)),
             ["（三）个人体会与收获"], size=24, bold=True, color=NAVY)
    # 字号 18 + space_after 30：17 号时六条全部单行但下方空三分之一，
    # 19 号时有四条折行显得碎。18 是这一页的平衡点。
    add_bullets(s, Cm(2.51), Cm(3.8), Cm(28.8), Cm(13.4), [
        ("从「会用库」到「会判断」　", "写爬虫用的是现成的库，真正难的是判断眼前这个现象意味着什么"),
        ("最深的印象是「实测」　", "每个结论都先跑一遍再看：选择器命中数、平台页数上限、限速触发阈值"),
        ("把踩过的坑写进文档　", "WAF、5 页上限、类名哈希、热度三口径——写下来才不用第二个人再踩一遍"),
        ("工程习惯的收获　", "分层、DRY、配置集中、口径标注，这些平时练过但没体会这么深"),
        ("下一步　", "给课题三接大语言模型做标题结构化；给课题二做连续采集看趋势；把公共层抽成共享包"),
        ("一句话总结　", "两周做三个课题，最大的收获不是技术点，而是一套可迁移的排查顺序"),
    ], size=18, line_space=1.3, space_after=30)

    # ---------- slide 15 致谢 ----------
    s = S[14]
    set_text(find(s, "矩形 4"), ["致  谢"], size=36, bold=True)
    # 模板只有一条标题，整页其余全空，放映时像掉了一页。补正文与落款。
    set_text(s.shapes.add_textbox(Cm(2.51), Cm(6.4), Cm(28.8), Cm(2.2)),
             ["感谢李伟朋、冯凯、朱双龙三位老师的指导，"],
             size=26, bold=False, color=GREY, align=PP_ALIGN.CENTER)
    set_text(s.shapes.add_textbox(Cm(2.51), Cm(8.8), Cm(28.8), Cm(2.2)),
             ["感谢各位评委老师的时间。"],
             size=26, bold=False, color=GREY, align=PP_ALIGN.CENTER)
    set_text(s.shapes.add_textbox(Cm(2.51), Cm(13.2), Cm(28.8), Cm(1.4)),
             ["请批评指正　·　二〇二六年十二月"],
             size=18, bold=True, color=NAVY, align=PP_ALIGN.CENTER)

    # ---------- 在成果页插入真实图表 ----------
    _insert_charts(prs, S)

    prs.save(str(OUT))
    print(f"已生成: {OUT}")
    return OUT


def _style_table(tbl, header_size=14, body_size=13):
    """统一表格样式：表头深蓝底白字，正文浅蓝隔行，蓝色细边框。

    不沿用模板表格自带的绿色填充——模板的绿色与本页蓝色标题栏不是一套色系，
    绿色表头配蓝色页眉会很跳。改成同色系更协调。
    """
    from pptx.oxml.ns import qn

    for r, row in enumerate(tbl.rows):
        for cell in row.cells:
            cell.margin_left = Cm(0.18)
            cell.margin_right = Cm(0.18)
            cell.margin_top = Cm(0.08)
            cell.margin_bottom = Cm(0.08)

            if r == 0:
                _fill_cell(cell, TBL_HEAD_BG)
            else:
                _fill_cell(cell, TBL_ROW_BG if r % 2 == 1 else TBL_ROW_BG2)

            for p in cell.text_frame.paragraphs:
                p.alignment = PP_ALIGN.CENTER
                for run in p.runs:
                    run.font.name = FONT
                    run.font.size = Pt(header_size if r == 0 else body_size)
                    if r == 0:
                        run.font.bold = True
                        run.font.color.rgb = TBL_HEAD_FG
                    else:
                        run.font.color.rgb = GREY


def _fill_cell(cell, hex_color):
    """给单元格填底色（走 XML，直接写 solidFill）。"""
    from pptx.oxml.ns import qn
    tcPr = cell._tc.get_or_add_tcPr()
    for old in tcPr.findall(qn("a:solidFill")):
        tcPr.remove(old)
    fill = tcPr.makeelement(
        "{http://schemas.openxmlformats.org/drawingml/2006/main}solidFill", {})
    clr = fill.makeelement(
        "{http://schemas.openxmlformats.org/drawingml/2006/main}srgbClr",
        {"val": hex_color})
    fill.append(clr)
    tcPr.append(fill)




# ============================================================
# 图表插入
# ============================================================

def _insert_charts(prs, S):
    """把 12 张真实图表插到对应页，充实版面并展示实际成果。

    插图前先删掉该页正文文本框，避免文字与图片重叠。
    """
    # 课题一：slide 3 目的页 → 放气温趋势
    # 四条要点文字底边约 9.3cm，图从 9.7cm 起，底边 17.1cm
    _put_chart(S[2], "w1_temp_trend.png",
               Cm(2.51), Cm(9.7), Cm(28.8), Cm(7.4),
               "课题一成果：未来 7 天气温趋势（郑州站 57083，2026-12-16 采集）",
               drop_textbox=True)

    # slide 4 是纯文字页，不插图（见该页注释）。原 m1_prov_bar / j3_scatter 两图在
    # 「系统设计」「系统实现」页已有更大的同类展示，这里不重复。

    # slide 5 实施过程页：两张宽幅结论图，左右各 14.1cm 宽。
    # 这一页只能给图 5.4cm 高，因此只放宽高比 ≥1.9 的图：
    # 比例 2.0 的图在 5.4cm 高时宽 10.8cm，几乎填满 14.1cm 的框；
    # 而价格区间分布表比例是 1.10（11 行 3 列的竖表），同样高度下只有 5.9cm 宽，
    # 数字在投影上糊成一片、框里还空一半。表留在报告正文里读，这一页换成结论图。
    _put_chart(S[4], "w3_advice_bar.png",
               Cm(2.51), Cm(10.7), Cm(14.1), Cm(5.4),
               "课题一：逐日出行建议", drop_textbox=False)
    _put_chart(S[4], "m1_prov_bar.png",
               Cm(17.2), Cm(10.7), Cm(14.1), Cm(5.4),
               "课题二：各省苹果均价", drop_textbox=False)

    # slide 8 系统设计页：右下角放内存分布图
    # 表格底边 11.85cm，左栏文字从 12.3cm 起；图与文字同高，从 12.1cm 起
    _put_chart(S[7], "j2_ram_pie.png",
               Cm(16.8), Cm(12.1), Cm(14.5), Cm(5.6),
               "课题三：全新机型内存分布", drop_textbox=False)

    # slide 9 系统实现页：右栏两张图，与左栏三段对齐
    # 图注只写图上真实有的东西：箱体是四分位区间、按中位数排序，没有做异常值剔除
    _put_chart(S[8], "m2_price_box.png",
               Cm(16.8), Cm(2.55), Cm(14.5), Cm(6.4),
               "课题二：各省价格箱线图（按中位数排序）", drop_textbox=False)
    _put_chart(S[8], "m3_city_top.png",
               Cm(16.8), Cm(9.9), Cm(14.5), Cm(6.4),
               "课题二：高价城市 TOP15", drop_textbox=False)

    # slide 12 难点页：文字底边约 11.3cm，图从 11.8cm 起，底边 17.4cm
    _put_chart(S[11], "j4_value_top.png",
               Cm(2.51), Cm(11.8), Cm(28.8), Cm(5.6),
               "课题三成果：高性价比商品 TOP12", drop_textbox=False)


def _put_chart(slide, png_name, left, top, max_w, max_h, cap,
               drop_textbox=False):
    """插入一张图表 + 说明文字。

    drop_textbox=True 时先删掉页面上原有的副标题占位框（「文本框 2」）。
    只删副标题，不删「文本框 1」——那是本页标题，删了标题栏就变成空白条。
    """
    png = CHARTS / png_name
    if not png.exists():
        print(f"  [跳过] 缺图 {png_name}")
        return None

    if drop_textbox:
        for sh in list(slide.shapes):
            if sh.name == "文本框 2":
                sh._element.getparent().remove(sh._element)

    add_picture_fit(slide, png, left, top, max_w, max_h)
    caption(slide, left, top + max_h, max_w, cap, size=12)
    return png


if __name__ == "__main__":
    build()

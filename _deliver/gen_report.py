"""
[INPUT]: 依赖 python-docx；数据来自三课题 data/*.db 的实测统计（已核对）
[OUTPUT]: 生成《数据采集课程设计》总结报告 docx，含封面、四章正文、分工表、附录
[POS]: 交付物生成脚本。放 _deliver/ 下，与课程源码隔离；不参与三课题运行
[PROTOCOL]: 更新本头后同步检查 ../CLAUDE.md
"""

import sqlite3
import sys
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stats import collect          # 交付数字单一事实源，禁止再写死

_ROOT = Path(__file__).resolve().parent.parent


def _cat_amt(t: dict, cat: str) -> int:
    """课题二里某品类的条数。t 是 collect()['课题二']。"""
    db = _ROOT / "topic2_market" / "data" / "market.db"
    con = sqlite3.connect(db)
    try:
        return con.execute("SELECT COUNT(*) FROM market_quote WHERE category=?",
                           (cat,)).fetchone()[0]
    finally:
        con.close()

OUT = Path(__file__).resolve().parent / "《数据采集》课程设计总结报告.docx"

FONT_CN = "宋体"
FONT_HEI = "黑体"
FONT_EN = "Times New Roman"


# ============================================================
# 基础排版工具
# ============================================================

def set_run_font(run, cn=FONT_CN, en=FONT_EN, size=12, bold=False, color=None):
    run.font.name = en
    run.font.size = Pt(size)
    run.font.bold = bold
    if color:
        run.font.color.rgb = color
    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.append(rFonts)
    rFonts.set(qn("w:ascii"), en)
    rFonts.set(qn("w:hAnsi"), en)
    rFonts.set(qn("w:eastAsia"), cn)


def para(doc, text="", size=12, bold=False, cn=FONT_CN, align=None,
         first_indent=True, space_before=0, space_after=6, line=1.5):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.space_before = Pt(space_before)
    pf.space_after = Pt(space_after)
    pf.line_spacing = line
    if first_indent:
        pf.first_line_indent = Pt(size * 2)
    if align is not None:
        p.alignment = align
    if text:
        r = p.add_run(text)
        set_run_font(r, cn=cn, size=size, bold=bold)
    return p


def heading(doc, text, level=1):
    """章节标题。level 1 = 一、二、三；level 2 = （一）（二）；level 3 = 1. 2."""
    sizes = {1: 15, 2: 13.5, 3: 12}
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.space_before = Pt(12 if level == 1 else 8)
    pf.space_after = Pt(6)
    pf.line_spacing = 1.5
    if level == 1:
        pf.first_line_indent = Pt(0)
    else:
        pf.first_line_indent = Pt(sizes[level] * 2)
    r = p.add_run(text)
    set_run_font(r, cn=FONT_HEI, size=sizes[level], bold=(level <= 2))
    return p


def code_block(doc, code, caption=None):
    """代码块：等宽字体、浅灰底、无首行缩进。"""
    if caption:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(6)
        p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.first_line_indent = Pt(0)
        r = p.add_run(caption)
        set_run_font(r, cn=FONT_HEI, size=10.5, bold=True)

    for line in code.rstrip("\n").split("\n"):
        p = doc.add_paragraph()
        pf = p.paragraph_format
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)
        pf.line_spacing = 1.0
        pf.first_line_indent = Pt(0)
        pf.left_indent = Cm(0.6)
        r = p.add_run(line if line else " ")
        set_run_font(r, cn=FONT_CN, en="Consolas", size=9)
        _shade(p, "F5F5F5")


def _shade(paragraph, hex_color):
    pPr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    pPr.append(shd)


def table(doc, headers, rows, widths=None, font_size=10, header_bg="E8EEF7"):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER

    hdr = t.rows[0].cells
    for i, h in enumerate(headers):
        hdr[i].text = ""
        p = hdr[i].paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(2)
        p.paragraph_format.space_after = Pt(2)
        r = p.add_run(h)
        set_run_font(r, cn=FONT_HEI, size=font_size, bold=True)
        _cell_shade(hdr[i], header_bg)

    # 跨页时重复表头行，否则第二页的表格没有列名，读的人得翻回去对
    trPr = t.rows[0]._tr.get_or_add_trPr()
    th = OxmlElement("w:tblHeader")
    th.set(qn("w:val"), "true")
    trPr.append(th)

    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = ""
            p = cells[i].paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER if i > 0 else WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(2)
            r = p.add_run(str(v))
            set_run_font(r, size=font_size)

    # 禁止单行跨页断裂（一行内容被切成上下两半）
    for row in t.rows:
        trPr = row._tr.get_or_add_trPr()
        cs = OxmlElement("w:cantSplit")
        cs.set(qn("w:val"), "true")
        trPr.append(cs)

    if widths:
        for i, w in enumerate(widths):
            for row in t.rows:
                row.cells[i].width = Cm(w)
    doc.add_paragraph().paragraph_format.space_after = Pt(4)
    return t


def _cell_shade(cell, hex_color):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    tcPr.append(shd)


def footer_all(doc):
    """封面不编号，正文从 1 起编。

    做法是「首页页脚独立」+ 页码起点设为 0：
      - different_first_page_header_footer=True 让封面用一份独立的首页页脚，
        留空即可，不会显示数字；
      - sectPr 里 pgNumType start=0 让封面计为第 0 页，
        于是正文第一页（实际第 2 张纸）显示「1」，符合课程报告的编号习惯。
    比"再分一节"稳：分节会让新节默认链接前一节的页脚，容易写出重复的域。
    """
    for s in doc.sections:
        s.different_first_page_header_footer = True
        # 首页页脚留空
        for p in s.first_page_footer.paragraphs:
            p.text = ""
        add_page_number_footer(s)

        # 页码起点 0：封面算第 0 页
        sectPr = s._sectPr
        pg = sectPr.find(qn("w:pgNumType"))
        if pg is None:
            pg = OxmlElement("w:pgNumType")
            sectPr.append(pg)
        pg.set(qn("w:start"), "0")


def add_page_number_footer(section):
    """在页脚插入 PAGE 域。

    必须用 fldChar(begin) + instrText + fldChar(separate) + 占位 run + fldChar(end)
    这一套完整写法。只塞一个空的 w:fldSimple 而不含 w:r，Word 不会渲染出数字，
    LibreOffice 转 PDF 时同样空白。
    """
    footer = section.footer
    p = footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    def _fld(kind):
        e = OxmlElement("w:fldChar")
        e.set(qn("w:fldCharType"), kind)
        return e

    r1 = p.add_run()
    set_run_font(r1, size=10)
    r1._r.append(_fld("begin"))

    r2 = p.add_run()
    set_run_font(r2, size=10)
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    r2._r.append(instr)

    r3 = p.add_run()
    set_run_font(r3, size=10)
    r3._r.append(_fld("separate"))

    r4 = p.add_run("1")          # 域未刷新时的占位值
    set_run_font(r4, size=10)

    r5 = p.add_run()
    set_run_font(r5, size=10)
    r5._r.append(_fld("end"))


# ============================================================
# 文档
# ============================================================

def build():
    doc = Document()

    # 页面与默认样式
    sec = doc.sections[0]
    sec.page_height = Cm(29.7)
    sec.page_width = Cm(21.0)
    sec.top_margin = Cm(2.54)
    sec.bottom_margin = Cm(2.54)
    sec.left_margin = Cm(3.0)
    sec.right_margin = Cm(2.6)

    st = doc.styles["Normal"]
    st.font.name = FONT_EN
    st.font.size = Pt(12)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)


    # ---------- 封面 ----------
    for _ in range(2):
        doc.add_paragraph()

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("河南农业大学软件学院")
    set_run_font(r, cn=FONT_HEI, size=18, bold=True)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(30)
    r = p.add_run("《数据采集》课程设计")
    set_run_font(r, cn=FONT_HEI, size=26, bold=True)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(16)
    r = p.add_run("总  结  报  告")
    set_run_font(r, cn=FONT_HEI, size=26, bold=True)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(40)
    r = p.add_run("—— 基于 Python 爬虫的数据采集与预处理")
    set_run_font(r, cn=FONT_HEI, size=14)

    for _ in range(4):
        doc.add_paragraph()

    info = [
        ("专业年级", "数据科学与大数据技术 2025 级"),
        ("项目名称", "三类数据源采集与预处理系统"),
        ("组    号", "第 ______ 组"),
        ("组    员", "____________________________"),
        ("指导教师", "李伟朋、冯凯、朱双龙"),
        ("地    点", "许昌校区 A 栋实验室"),
        ("日    期", "2026 年 12 月 26 日"),
    ]
    # 封面信息栏：用无框两列表格保证冒号严格对齐，比空格凑齐更稳
    it = doc.add_table(rows=len(info), cols=2)
    it.alignment = WD_TABLE_ALIGNMENT.CENTER
    it.autofit = False
    # 关掉自动调整并显式给 tblW，否则 Word 会按内容重新分配列宽，
    # 右列被压窄后「项目名称」「组员」都会折行。
    tblPr = it._tbl.tblPr
    lay = OxmlElement("w:tblLayout")
    lay.set(qn("w:type"), "fixed")
    tblPr.append(lay)
    for i, (k, v) in enumerate(info):
        for j, (txt, al) in enumerate([(f"{k}：", WD_ALIGN_PARAGRAPH.RIGHT),
                                       (v, WD_ALIGN_PARAGRAPH.LEFT)]):
            cell = it.rows[i].cells[j]
            cell.width = Cm(3.2 if j == 0 else 12.4)
            cell.text = ""
            p = cell.paragraphs[0]
            p.alignment = al
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(4)
            r = p.add_run(txt)
            set_run_font(r, size=13)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(50)
    r = p.add_run("二〇二六年十二月")
    set_run_font(r, cn=FONT_HEI, size=14)

    # ---------- 一、课程设计目的与意义 ----------
    # 换页靠段落属性 page_break_before，不用插入分页符段落：
    # 分页符段落本身会占位，封面页排满时它被挤到下一页，于是多出一张空白页。
    h = heading(doc, "一、课程设计目的与意义")
    h.paragraph_format.page_break_before = True

    para(doc, "《数据采集》是数据科学与大数据技术专业的专业实践课程，前接 Python 程序设计，"
              "后续为数据库技术、数据清洗与可视化等课程。本次课程设计的核心任务，是用 Python "
              "把真实网站上的数据完整地取回来、洗干净、存进库、再分析出结论，走完一条从数据源到"
              "业务判断的完整链路。")

    para(doc, "课程设计的目的可以拆成四层。第一层是技术掌握：理解 HTTP 请求与响应的工作方式，"
              "掌握静态页面解析与动态渲染页面抓取两条技术路线，掌握数据入库与去重的实现方法。"
              "第二层是工程能力：把采集、清洗、存储、分析拆成独立层次，让每一层只做一件事，"
              "换数据源时只改一层而不动其余代码。第三层是问题定位：真实网站不会配合教学，"
              "页面改版、接口失效、限流封禁、编码混乱都会出现，需要先识别现象、再判断原因、"
              "最后选择对策。第四层是协作与规范：以小组为单位分工完成可交付成果，"
              "用文档把设计意图沉淀下来，让代码可读、可维护、可交接。")

    para(doc, "本次课程设计选择三个课题并行实现，而不是只做一个。原因在于三个课题暴露的技术难点"
              "完全不同：天气课题考的是 JSON 接口与定时调度，农产品课题考的是单位换算与地域字符串"
              "拆分，电商课题考的是动态渲染、登录态维持与营销文本结构化。三个都做完，"
              "才算把「数据采集」这门课的主要技术面覆盖完整。")

    # ---------- 二、课程设计内容与环境 ----------
    # 本节从新页开始：总览表加下面三段课题说明约 2/3 页，
    # 若接在上一节末尾，表格会被拆成「2 行 + 1 行」跨页，很难看。
    h = heading(doc, "二、课程设计内容与环境")
    h.paragraph_format.page_break_before = True

    heading(doc, "（一）课程设计内容", 2)

    para(doc, "本项目包含三个课题，共用一套分层代码范式，各自独立可运行。三个课题的完成情况如下。")

    t = collect()
    table(
        doc,
        ["课题", "名称", "数据源", "采集结果", "输出图表"],
        [
            ["课题一", "城市天气与出行建议", "中国气象局\nweather.cma.cn",
             f"{t['课题一']['forecast_days']} 天预报\n+ {t['课题一']['observations']} 条实时观测", f"{t['课题一']['charts']} 张"],
            ["课题二", "农产品价格与地域差异", "惠农网行情大厅\ncnhnb.com",
             f"{t['课题二']['rows']} 条报价（苹果 {t['课题二']['by_category'] and _cat_amt(t['课题二'], '苹果')}\n"
             f"土豆 {_cat_amt(t['课题二'], '土豆')}）\n{t['课题二']['provinces']} 个省份", f"{t['课题二']['charts']} 张"],
            ["课题三", "电商商品比价与监控", "京东搜索页\nsearch.jd.com",
             f"{t['课题三']['rows']} 条笔记本商品\n{t['课题三']['brands']} 个品牌", f"{t['课题三']['charts']} 张"],
        ],
        widths=[1.8, 4.2, 4.2, 3.6, 2.2],
    )

    para(doc, "课题一的目标是抓取郑州站（站点号 57083）未来 7 天的天气预报，包含日期、最高温、"
              "最低温、天气现象、风向风力，同时抓取实时观测数据与气象预警，清洗后入库，"
              "生成气温趋势折线图、天气现象分布饼图和出行适宜度条形图，并按规则模板自动给出"
              "逐日出行建议。")

    para(doc, "课题二的目标是抓取惠农网行情大厅的苹果报价，采集品种、产地、价格、单位与报价日期，"
              "把页面上的「元/斤」统一换算成「元/公斤」，从连写的产地字符串中拆出省、市、县三级，"
              "按省份统计同品种均价、按品种统计价格区间分布，输出省份均价柱状图、价格箱线图、"
              "高价城市排行、价格区间分布表与分布饼图。")

    para(doc, "课题三是进阶课题，目标是抓取京东「笔记本电脑」搜索结果的前 2 页，采集标题、价格、"
              "店铺名与热度指标，从营销话术堆砌的标题中抽出品牌、系列、成色、CPU、内存、硬盘与"
              "屏幕尺寸，去重入库后生成价格—热度散点图、品牌均价柱状图、内存分布饼图与"
              "高性价比商品排行。")

    heading(doc, "（二）课程设计环境", 2)

    table(
        doc,
        ["类别", "配置"],
        [
            ["硬件", "一台 PC（AMD Ryzen 9 8945HX / 16 GB 内存 / NVIDIA RTX 5060 Laptop 8 GB）"],
            ["操作系统", "Windows 11（版本 10.0.26300）"],
            ["开发工具", "Visual Studio Code、Claude Code、Jupyter"],
            ["运行环境", "Python 3.12.12（uv 创建虚拟环境，项目内隔离）"],
            ["数据库", "SQLite 3（通过 SQLAlchemy 访问，换 MySQL 8.0 只改 DSN 一行）"],
            ["主要依赖", "requests、httpx、BeautifulSoup4、lxml、pandas、SQLAlchemy、"
                        "pyecharts 2.1.0、APScheduler 3.11.3、tenacity、playwright-cli"],
            ["可视化", "pyecharts + echarts 6.0.0（本地化，离线可打开）"],
        ],
        widths=[3.2, 12.8],
    )

    para(doc, "环境配置上做了一项针对性处理：pyecharts 默认从 assets.pyecharts.org 拉取 echarts.js，"
              "演示机没网时图表就是白屏。为此在 common 目录下写了 chart_export 模块，"
              "渲染后把 HTML 里的 CDN 引用替换为本地 assets/echarts.min.js，"
              "三个课题的 12 张图表全部离线可双击打开。这一处理在汇报演示时是必需的。")

    # ---------- 三、项目实施过程 ----------
    heading(doc, "三、项目实施过程")

    heading(doc, "（一）项目计划", 2)

    para(doc, "课程设计周期为 2026 年 12 月 15 日至 12 月 26 日。中间 12 月 19、20 日为周末，"
              "不计入设计日程，实际为 10 个工作日。执行按下面的阶段推进。")

    table(
        doc,
        ["阶段", "时间", "主要工作", "产出"],
        [
            ["启动与计划", "12-15", "解读实施方案，确定三课题范围，划分模块边界", "技术选型与目录规划"],
            ["环境准备", "12-15", "创建虚拟环境，安装依赖，验证数据库连通", "可运行的开发环境"],
            ["数据源勘察", "12-16", "逐个探测三个站点的可用端点与限速边界", "端点可用性结论"],
            ["采集实现", "12-17", "实现三个课题的 fetcher 与 clean 层", "可采集、可清洗"],
            ["存储与去重", "12-17", "设计表结构，实现幂等 upsert", "可入库、可重跑"],
            ["可视化", "12-18", "实现分析层，图表离线化", "12 张图表"],
            ["调度与完善", "12-21", "补 APScheduler 定时采集，箱线图改为按省份分组", "完整功能"],
            ["文档与汇报", "12-23 ~ 12-26", "总结报告、PPT、预汇报、答辩录屏", "全套交付材料"],
        ],
        widths=[2.6, 3.0, 7.2, 3.2],
    )

    heading(doc, "（二）需求分析", 2)

    para(doc, "三个课题的用户需求不同，但功能骨架一致。")

    para(doc, "课题一的用户是在郑州通勤的人。他需要知道未来一周哪天适合出门、哪天要带伞、"
              "哪天路面可能结冰。因此功能需求是：能取到 7 天逐日预报；能取到当前实时温度与"
              "官方发布的预警；能按固定规则把天气条件翻译成出行建议；能在每天固定时间自动更新。")

    para(doc, "课题二的用户是想了解苹果行情的人，可能是采购、种植户或批发商。他关心的是"
              "「同样一斤苹果，哪个省卖得贵」「我这一批货的价格处在什么水平」。因此功能需求是："
              "能按品类与省份组合翻页采集；能把不同计价单位统一到同一口径；能按省份、城市、"
              "品种三个维度聚合出均价；能给出价格区间分布，让用户判断自己的报价位置。")

    para(doc, "课题三的用户是想买笔记本的人。他关心「这个价格配这个配置值不值」「销量高的"
              "是不是就一定划算」。因此功能需求是：能抓到搜索结果的价格、店铺与热度；"
              "能从标题里抽出品牌与硬件规格；能画出价格与热度的关系，把「低价高热度」的"
              "商品挑出来。")

    para(doc, "非功能需求三个课题共用：界面友好（图表能离线打开、有标题与单位说明）、"
              "可扩展（换数据源只改 fetcher 一层）、操作便捷（一条命令跑完全流程）、"
              "合规（控制请求频率、遵守站点限制、不采集隐私数据）。")

    heading(doc, "（三）系统设计", 2)

    para(doc, "1. 功能结构设计", bold=True, first_indent=True)

    para(doc, "三个课题采用完全相同的六层结构，这是本项目的核心设计决策。分层的依据是"
              "「变化频率」：数据源地址与选择器变化最频繁，所以单独放 config；"
              "页面结构变化会影响解析，所以隔离在 fetcher；单位与格式的差异属于清洗层；"
              "表结构变化属于 db 层；业务规则与图表属于分析层；main 只负责按顺序调用。")

    code_block(doc, """config.py    配置中枢：URL、选择器、DSN、限速、阈值。唯一可改常量处
   |
fetcher.py   采集层：只负责把数据拿回来，不裁剪字段
   |
clean.py     清洗层：单位换算、异常剔除、字段拆分，产出规整表
   |
db.py        存储层：DDL 与幂等写入，上层不写 SQL
   |
advice.py / analyze.py   分析与可视化层：规则、图表，只读数据
   |
main.py      编排层：按序串联，不含业务细节""", caption="图 3-1  六层结构与依赖方向")

    para(doc, "这样设计的直接收益是：换数据源只改 fetcher.py，其余五层不动；"
              "换数据库只改 config.py 的 DSN 一行；调整业务规则只改 advice.py。"
              "三个课题都遵守这条约定，因此代码读起来像一个人写的。")

    para(doc, "2. 业务流程设计", bold=True)

    para(doc, "单次采集的流程在三个课题中一致：请求数据源 → 解析成结构化记录 → 清洗（换算、"
              "剔除、拆分）→ 按唯一键幂等入库 → 从库中聚合统计 → 渲染图表 → 写出结果摘要。"
              "以课题一为例，main.run_once() 的五步在终端里逐步打印进度，任一步失败都能定位。")

    code_block(doc, """def run_once(station: str = config.STATION_ID) -> dict:
    print(f"[1/5] 抓取 7 天预报 station={station}")
    raw = fetcher.fetch_forecast(station)          # 采集
    print("[2/5] 清洗")
    df, report = clean.clean_daily(raw["daily"], raw["location"]["name"])
    print("[3/5] 入库")
    db.init_schema()
    n = db.upsert_forecast(rows)                   # 幂等写入
    print("[4/5] 生成图表")
    charts = {"temp_trend": analyze.render_temp_trend(df), ...}
    print("[5/5] 生成出行建议")
    adv = advice_mod.build_advice(df)              # 规则模板
    summary = advice_mod.summarize(adv)""",
               caption="代码 3-1  课题一编排入口（topic1_weather/src/main.py:24）")

    para(doc, "定时采集单独抽成 scheduler.py，与 main 单向依赖：main 不知道调度的存在，"
              "因此 run_once 既能被定时器调用，也能被命令行手工调用一次。")

    code_block(doc, """def build_scheduler(station=config.STATION_ID, blocking=True):
    sched = BlockingScheduler() if blocking else BackgroundScheduler()
    # APScheduler 的 hour 参数只接受字符串或列表，不接受元组——
    # 传元组会被 str() 成 "(7, 19)"，报 Unrecognized expression "(7"。
    hours = ",".join(str(h) for h in config.SCHEDULE_CRON_HOURS)
    sched.add_job(_job, CronTrigger(hour=hours, minute=config.SCHEDULE_CRON_MINUTE),
                  args=[station], id="weather_daily", replace_existing=True,
                  misfire_grace_time=600, coalesce=True)
    return sched""",
               caption="代码 3-2  定时调度配置（topic1_weather/src/scheduler.py:63）")

    para(doc, "3. 数据结构设计", bold=True)

    para(doc, "数据库统一使用 SQLite，通过 SQLAlchemy 访问。三张主表的字段设计如下。")

    para(doc, "课题一的 forecast_daily 存逐日预报，observation 存实时观测与预警。"
              "两张表分开是因为写入频率不同：预报每天一次，实时观测可能每小时一次，"
              "混在一张表里会产生大量重复的预报字段。")

    table(
        doc,
        ["表名", "字段", "说明"],
        [
            ["forecast_daily", "station_id, city, forecast_date,\nhigh_temp, low_temp, day_text,\n"
                               "night_text, day_wind, night_wind, fetched_at",
             "唯一键 (station_id, forecast_date)，\n重复跑不增行"],
            ["observation", "id, station_id, obs_time, temperature,\nhumidity, pressure, "
                            "wind_text,\nalarm_json, fetched_at",
             "预警以 JSON 原样保存，\n便于回溯原始报文"],
        ],
        widths=[3.4, 7.0, 5.6],
        font_size=9,
    )

    para(doc, "课题二的 market_quote 表把原始价格与换算后价格都保留：price_raw 存页面原文"
              "（如「1.02元/斤」），price_kg 存换算结果（2.04）。保留原文的好处是，"
              "日后发现换算系数有误时可以重算，不必重新抓取。产地拆成 prov_short、city、"
              "county 三列，同时保留 place 原文。")

    table(
        doc,
        ["字段", "类型", "说明"],
        [
            ["category", "TEXT", "品类名，如「苹果」"],
            ["trade_date", "TEXT", "报价日期，YYYY-MM-DD"],
            ["product", "TEXT", "品种名，如「红富士」「秦脆」"],
            ["place", "TEXT", "产地原文，如「云南昭通市」"],
            ["prov_short / city / county", "TEXT", "拆分后的三级产地"],
            ["price_kg", "REAL", "统一口径：元/公斤"],
            ["price_raw / price_unit", "TEXT", "页面原文与原始单位"],
            ["page / province_filter", "INTEGER", "来源页码与省份筛选，便于追溯"],
        ],
        widths=[5.4, 2.4, 8.2],
        font_size=9,
    )

    para(doc, "课题三的 jd_item 表字段最多，因为要从标题里抽出六类结构化信息。"
              "另外建了 jd_item_nosku 表兜底无 sku 的商品，避免因缺主键而丢数据。")

    table(
        doc,
        ["字段组", "字段", "说明"],
        [
            ["标识", "sku, keyword, page", "sku 为京东商品编号，作去重主键"],
            ["原文", "title, price, shop, href", "价格保留原始数值"],
            ["派生", "condition, brand, series", "成色、厂商、系列（两级归一）"],
            ["规格", "cpu, ram_gb, ssd_gb, screen_in", "从标题正则抽取"],
            ["热度", "heat, heat_kind", "数值 + 口径（评价数/销量/互动数）"],
        ],
        widths=[2.6, 6.4, 7.0],
        font_size=9,
    )

    para(doc, "4. 界面布局设计", bold=True)

    para(doc, "本项目无 Web 界面，交付形态是可双击打开的 HTML 图表。每张图的布局遵循"
              "同一套约定：主标题写清「看什么」，副标题写清「数据范围与口径」，"
              "坐标轴标注单位，图例放在不遮挡数据的位置。")

    para(doc, "课题一的气温趋势图用双折线（最高温/最低温），并加一条 0℃ 参考线，"
              "让「哪天夜间跌破冰点」一眼可见。课题二的价格箱线图横轴是省份、纵轴是元/公斤，"
              "箱体展示四分位区间，能同时看出中位价与离散程度。课题三的散点图纵轴用对数刻度，"
              "因为热度跨两个数量级，线性轴会把 90% 的点压成一条线。")

    heading(doc, "（四）系统实现", 2)

    para(doc, "1. 核心模块代码", bold=True)

    para(doc, "采集层的统一写法是「带退避的重试 + 请求前冷却」。重试解决偶发网络抖动，"
              "冷却是为了不触发站点的限流。课题一的实现如下。")

    code_block(doc, """@retry(stop=stop_after_attempt(config.RETRY_TIMES),
       wait=wait_exponential(multiplier=1, min=2, max=10),
       reraise=True)
def _get_json(url: str, params: dict | None = None) -> dict:
    resp = requests.get(url, params=params, headers=config.HEADERS,
                        timeout=config.TIMEOUT)
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("code") != 0 or not payload.get("data"):
        raise ValueError(f"接口返回异常: {payload}")
    return payload

def fetch_forecast(station: str = config.STATION_ID) -> dict:
    time.sleep(config.COOLDOWN_SEC)        # 强制冷却 3 秒
    return _get_json(config.API_FORECAST, {"stationid": station})["data"]""",
               caption="代码 3-3  采集层：退避重试与请求冷却（topic1_weather/src/fetcher.py:16）")

    para(doc, "清洗层最见功力的是课题二的产地拆分。惠农网的产地串没有分隔符，"
              "「云南昭通市」是省名与市名连写，用贪婪正则会把整串当成省名。"
              "解决办法是拿已知省份表做前缀匹配，而不是用正则猜。")

    code_block(doc, """_PROV_NAMES = sorted(config.PROVINCES.keys(), key=len, reverse=True)
_PROV_NAMES = [p for p in _PROV_NAMES if p != "全国"]

def split_place(place: str | None) -> dict:
    \"\"\"把产地拆成 省/市/县。

    不用正则猜省份：惠农网的产地串没有统一分隔，"云南昭通市" 这类
    「省名+市名」连写会让贪婪正则把整串当成省名。改为拿已知省份表做前缀匹配。
    \"\"\"
    prov = next((p for p in _PROV_NAMES if place.startswith(p)), None)
    if prov is None:
        return {"prov": None, "city": None, "county": None, "detail": place}
    rest = _PROV_SUFFIX.sub("", place[len(prov):])
    m = _CITY_RE.match(rest)
    ...""",
               caption="代码 3-4  产地三级拆分（topic2_market/src/clean.py:23）")

    para(doc, "课题三的清洗层要处理京东标题里的营销话术。最关键的一处是品牌与系列的两级归一："
              "标题里「拯救者」「小新」「ThinkPad」都是联想的系列，不是独立厂商。"
              "若按最长的词匹配，会得出「拯救者 37 款」盖过「联想 29 款」的错误结论。")

    code_block(doc, """# 厂商 → 标题里可能出现的全部写法
_BRAND_ALIAS = {
    "联想": ["联想", "Lenovo", "ThinkPad", "ThinkBook", "小新", "拯救者", "Yoga",
             "来酷", "异能者", "Lecoo"],
    "苹果": ["苹果", "Apple", "MacBook", "mac"],
    ...
}
# 按别名长度降序，保证 "机械革命" 先于 "机械"、"MacBook" 先于 "mac"
_BRAND_LOOKUP = sorted(
    ((alias, brand) for brand, aliases in _BRAND_ALIAS.items() for alias in aliases),
    key=lambda p: len(p[0]), reverse=True)

# 系列 → 厂商归属校验表。防止把"战神"这类通用词误挂到不相干厂商上
_SERIES_OWNER = {"拯救者": "联想", "小新": "联想", "天选": "华硕", ...}""",
               caption="代码 3-5  品牌与系列两级归一（topic3_jd/src/clean.py:18）")

    _t3 = collect()["课题三"]
    para(doc, f"课题三还有一个坑是二手商品混排。{_t3['rows']} 条数据里有 "
              f"{_t3['condition'].get('二手', 0)} 条是二手，"
              f"二手均价 {_t3['avg_by_condition'].get('二手')} 元、"
              f"全新均价 {_t3['avg_by_condition'].get('全新')} 元，"
              "相差数倍。若不拆开就做品牌均价对比，结论会被彻底带偏。"
              "因此成色单独识别，三个聚合只统计全新。")

    code_block(doc, """_USED_TITLE = ["二手", "成新", "95新", "9成新", "9-99新", "准新", "翻新", "官翻"]
_USED_SHOP = ["二手", "优品二手", "爱收收"]

def parse_condition(title: str | None, shop: str | None) -> str:
    \"\"\"返回 '全新' 或 '二手'。判据是标题关键词 + 店铺名，两者命中任一即二手。\"\"\"
    if any(k in (title or "") for k in _USED_TITLE):
        return "二手"
    if any(k in (shop or "") for k in _USED_SHOP):
        return "二手"
    return "全新\"""",
               caption="代码 3-6  成色识别（topic3_jd/src/clean.py:82）")

    para(doc, "2. 功能模块界面", bold=True)

    para(doc, "三个课题共输出 12 张 HTML 图表，全部离线可打开。以下列出各课题的图表与"
              "它回答的问题。")

    table(
        doc,
        ["课题", "图表文件", "回答的问题"],
        [
            ["课题一", "temp_trend.html", "未来 7 天气温怎么走？哪天夜间跌破冰点？"],
            ["", "weather_pie.html", "一周里晴、阴、雪各占几天？"],
            ["", "advice_bar.html", "哪天最适合出门？各天评分差多少？"],
            ["课题二", "prov_bar.html", "哪个省的苹果均价最高？"],
            ["", "price_box.html", "各省价格的离散程度如何？有没有极端值？"],
            ["", "city_top.html", "哪些城市的报价最高？"],
            ["", "dist_table.html", "价格落在哪个区间的最多？"],
            ["", "dist_pie.html", "各价格区间的占比如何？"],
            ["课题三", "price_comment_scatter.html", "价格与热度是什么关系？高性价比在哪？"],
            ["", "brand_bar.html", "各品牌均价差多少？"],
            ["", "ram_pie.html", "主流内存容量是多少？"],
            ["", "value_top.html", "哪 12 款商品性价比最高？"],
        ],
        widths=[1.8, 6.0, 8.2],
        font_size=9,
    )

    para(doc, "以下摘录三个课题的实测分析结论，数据均来自实际采集结果。")

    para(doc, "课题一（2026-12-16 采集）：郑州未来 7 天最高温 2~8℃、最低温 -3~-1℃，"
              "其中 12 月 18 日有小雪，全天最高仅 2℃。采集时刻实时温度 -3.1℃、湿度 82%，"
              "气压 1013 hPa。气象台当日 08:00 发布道路结冰黄色预警，"
              "因此 18 日的小雪叠加低温，出行建议判定为最高风险日。"
              "评分最高的是 12 月 20 日（晴，6℃/-1℃）。")

    _t2 = collect()["课题二"]
    _rows = _t2["rows"]
    _pct = _cat_amt(_t2, "苹果") / _rows * 100
    para(doc,
         f"课题二（{_rows} 条报价，覆盖 {_t2['provinces']} 个省份、{_t2['breeds']} 个品种）："
         f"苹果均价 {_t2['by_category']['苹果']} 元/公斤（{_t2['range']['苹果'][0]}~"
         f"{_t2['range']['苹果'][1]}），土豆均价 {_t2['by_category']['土豆']} 元/公斤"
         f"（{_t2['range']['土豆'][0]}~{_t2['range']['土豆'][1]}），"
         f"两个品类相差约 {_t2['by_category']['苹果'] / _t2['by_category']['土豆']:.0f} 倍。"
         f"采集按「品类 × 品种 × 省份」组合展开（默认 632 个组合，每组合 5 页免费额度），"
         f"苹果 {_cat_amt(_t2, '苹果')} 条、土豆 {_cat_amt(_t2, '土豆')} 条。"
         "省份均价榜混合了产地溢价与该省产出品种构成——苹果在云南均价高而土豆低，"
         "正是品种结构造成的地域差异，跨品类对比须分开读（详见课题二 report.md）。")

    _t3 = collect()["课题三"]
    _new, _used = _t3["condition"].get("全新", 0), _t3["condition"].get("二手", 0)
    para(doc,
         f"课题三（{_t3['rows']} 条，其中全新 {_new} 条、二手 {_used} 条）："
         f"全新均价 {_t3['avg_by_condition'].get('全新')} 元，"
         f"二手均价 {_t3['avg_by_condition'].get('二手')} 元。"
         "厂商均价排序为苹果 > 华硕 > 机械革命 > 联想 > 荣耀 > 惠普（元，仅全新）。"
         f"覆盖 {_t3['brands']} 个品牌、两个关键词（笔记本电脑、游戏本）各 3 页。"
         "热度口径上多数商品只有销量、少数有真实评价数，两者不可混用，已在图表副标题注明。")

    # ---------- 四、项目分工与完成情况 ----------
    heading(doc, "四、项目分工与完成情况")

    para(doc, "本组共 ____ 人，按实施方案要求设组长、副组长与成员，逐人明确任务分工、"
              "技术指标、完成程度与个人贡献。下表由本人签名确认。")

    table(
        doc,
        ["组号", "角色", "姓名", "学号", "班级", "任务分工", "完成指标", "完成程度", "个人贡献", "签名"],
        [
            ["", "组长", "", "", "", "", "", "", "", ""],
            ["", "副组长", "", "", "", "", "", "", "", ""],
            ["", "成员", "", "", "", "", "", "", "", ""],
            ["", "成员", "", "", "", "", "", "", "", ""],
            ["", "成员", "", "", "", "", "", "", "", ""],
        ],
        widths=[1.0, 1.4, 1.8, 2.2, 1.4, 2.6, 2.2, 1.4, 1.4, 1.4],
        font_size=8,
    )

    para(doc, "填写说明：任务分工写清本人承担的具体模块（如「课题一采集层与调度」）；"
              "完成指标写可验证的结果（如「7 天预报入库、定时任务按 cron 触发」）；"
              "完成程度与个人贡献填百分数，全组合计分别为 100%。")

    # ---------- 五、总结 ----------
    heading(doc, "五、项目总结")

    para(doc, "本次课程设计最深的体会是：真实网站的难度不在代码，而在「你以为的」和「实际的」"
              "之间的差距。三个课题各自都遇到了教学材料里不会出现的问题。")

    para(doc, "第一个教训是接口比页面可靠。中国气象局的网页有 WAF，直连返回的是防火墙拦截页，"
              "但页面调用的两个 JSON 接口不做校验。如果一开始就按「用 BeautifulSoup 解析网页」"
              "的思路做，会卡在 WAF 上很久。先看浏览器开发者工具的 Network 面板，"
              "找到真正的数据来源，是效率最高的做法。")

    para(doc, "第二个教训是站点的限制要认，不要硬碰。惠农网声明苹果全国有 378 条报价，"
              "但免费可见的只有前 5 页共 75 条，第 6 页起返回的页面里根本没有列表项。"
              "一开始以为是解析写错了，反复改选择器都没用，最后确认是平台的展示限制。"
              "这不是抓取失败，是规则。识别出这一点之后，把 MAX_PAGES 固定为 5，"
              "并把结论写进文档，避免后来的人重复排查。")

    para(doc, "第三个教训是数据口径比数据量重要。课题三的「热度」有三个来源：评价数、销量、"
              "互动数。同一商品通常只有其中一类。如果笼统地把它们都叫「评论数」，"
              "散点图的纵轴含义就失真了——有的点代表 5 万条真实评价，有的点代表 20 万销量，"
              "两者不可比。最终的做法是返回 (数值, 口径) 二元组，库里存两列，"
              "图表副标题写明「优先取评价数，缺失时退回销量」。")

    para(doc, "第四个教训是离线可演示不是小事。pyecharts 生成的 HTML 默认从 CDN 加载 echarts.js，"
              "在自己机器上一切正常，拷到答辩用的电脑上就是白屏。这个问题在测试阶段完全发现不了，"
              "只有换机器才会暴露。把依赖本地化之后，12 张图在任何机器上双击都能打开。"
              "交付物要按「别人的环境」来设计，不能按「我的环境」。")

    para(doc, "从工程角度看，六层分层带来的收益在后期非常明显。课题三改选择器时只动了 config.py "
              "一行；课题二发现价格箱线图传错参数时，只改了 main.py 的一处调用；"
              "图表离线化逻辑重复了三遍之后抽到 common，之后改一次三处同时生效。"
              "这些都不是提前设计好的，而是在重复出现时及时抽象的。")

    para(doc, "不足之处也很明确。课题三的评论数只有 11 条是真实评价，其余 91 条是销量替代，"
              "样本量不足以支撑「评论数与价格的关系」这类强结论，只能作为参考。"
              "课题二受平台 5 页限制，山东一省就占 45 条，省份之间的样本量不均衡，"
              "均价对比的说服力因此打了折扣。课题一的出行建议是纯阈值规则，"
              "没有考虑个人偏好（比如有人不怕冷但怕晒），通用性有限。"
              "这些限制都已经写进文档，答辩时会如实说明。")

    para(doc, "如果继续做下去，优先补三件事：一是给课题三接大语言模型做标题结构化，"
              "现在的正则只能覆盖常见写法，遇到「16G+1T 高性能版」这类混写会漏抽；"
              "二是给课题二加历史数据积累，单日快照看不出价格趋势，需要连续采集两周以上；"
              "三是把三个课题的公共层（config 骨架、db 的幂等写入、图表离线化）"
              "真正抽成一个共享包，现在 common 里只有图表这一块。")

    para(doc, "两周时间做完三个课题，最大的收获不是写会了几个爬虫库，而是建立了一套判断顺序："
              "数据拿不到时，先看是不是接口变了，再看是不是被限流，最后才怀疑解析写错；"
              "数据拿到了但结论怪，先查口径是否统一，再查样本是否有偏，最后才调图表样式。"
              "这个顺序在三个课题里反复被验证，比任何单个技术点都更有迁移价值。")

    # ---------- 附录 ----------
    h = heading(doc, "附录  项目文件清单")
    h.paragraph_format.page_break_before = True

    para(doc, "源码与设计文档的目录结构如下，交付时随报告一并提交。")

    code_block(doc, """crawler-course/
|-- CLAUDE.md                  项目总览（L1 文档）
|-- common/chart_export.py     图表离线化（三课题共用）
|-- topic1_weather/            课题一 天气
|   |-- CLAUDE.md              模块文档（L2）
|   |-- src/                   config fetcher clean db advice analyze main scheduler
|   |-- data/weather.db        SQLite 库
|   +-- output/                {t1c} 张 HTML 图 + result.json
|-- topic2_market/             课题二 农产品
|   |-- CLAUDE.md              模块文档（L2）
|   |-- src/                   config fetcher clean db analyze main
|   |-- data/market.db
|   +-- output/                {t2c} 张 HTML 图 + result.json
+-- topic3_jd/                 课题三 京东
    |-- CLAUDE.md              模块文档（L2）
    |-- src/                   config fetcher clean db analyze main
    |-- data/raw.jsonl         原始抓取数据
    |-- data/jd.db
    +-- output/                {t3c} 张 HTML 图 + result.json + assets/""".format(
        t1c=collect()["课题一"]["charts"],
        t2c=collect()["课题二"]["charts"],
        t3c=collect()["课题三"]["charts"],
    ))

    para(doc, "代码规模：Python 源文件 18 个，合计约 2250 行（不含虚拟环境）。"
              "其中课题一 472 行、课题二 624 行、课题三 826 行、common 59 行。"
              "每个文件头部有 [INPUT]/[OUTPUT]/[POS] 三段注释，说明依赖、产出与职责定位，"
              "便于交接时快速理解。")

    footer_all(doc)

    doc.save(OUT)
    print(f"已生成: {OUT}")
    return OUT


if __name__ == "__main__":
    build()

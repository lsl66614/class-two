"""
[INPUT]: 依赖 02《数据采集课程设计》个人记录与总结-拟稿.docx 模板；依赖 python-docx 操作表格与 run
[OUTPUT]: 生成三个角色版本的个人记录与总结（各含封面 + 个人总结 + 十天记录）
[POS]: _deliver 下第三份文档生成器，与 gen_report.py / gen_ppt.py 并列。
        内容源在 record_content.VERSIONS，这里只管版式：只填模板已有的表格，
        不新建版式——纸质版要按学院模板打印装订。
[PROTOCOL]: 更新本头后同步检查 ../CLAUDE.md
"""

import sys
from pathlib import Path

from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml.ns import qn
from docx.shared import Pt

import record_content

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "templates" / "02《数据采集课程设计》个人记录与总结-拟稿.docx"

# 正文字体：模板单元格已用仿宋 12 磅，这里保持同一口径。
# 不换成宋体——纸质表格里仿宋更窄，同样字数占的行数少。
FONT_CN = "仿宋"
FONT_EN = "Times New Roman"
SIZE = Pt(11)
LINE = Pt(17)


# ============================================================
# 单元格写入
# ============================================================

def clear_cell(cell):
    """只留第一个空段落，删掉其余段落。

    模板的空白单元格里往往有多个空段落（用来撑行高）。不清掉的话，
    文字会写进第一个段落，后面留一串空行，打印出来中间断开。
    """
    ps = cell.paragraphs
    for p in ps[1:]:
        p._element.getparent().remove(p._element)
    p0 = ps[0]
    for r in list(p0.runs):
        r._element.getparent().remove(r._element)
    return p0


def write_cell(cell, blocks, size=SIZE, indent=True, align=None,
               bold_first=False):
    """把若干段文字写进单元格。

    blocks 里每一项是一个段落。indent=True 时首行缩进 2 字符——
    仿宋 12 磅一个字 12 磅，2 字符就是 24 磅，不用字符单位换算。

    以 "# " 开头的段落当小节标题处理：去掉井号、加粗、不缩进、前后各留
    3 磅间距。模板要求总结分「内容总结」与「体会收获」两节，靠这个前缀
    实现——不在数据模块里写版式，也不在版式里硬编码节名。
    """
    p0 = clear_cell(cell)
    for i, text in enumerate(blocks):
        p = p0 if i == 0 else cell.add_paragraph()
        heading = text.startswith("# ")
        if heading:
            text = text[2:]
        pf = p.paragraph_format
        pf.line_spacing_rule = WD_LINE_SPACING.AT_LEAST
        pf.line_spacing = LINE
        pf.space_before = Pt(3) if heading else Pt(0)
        pf.space_after = Pt(3) if heading else Pt(0)
        pf.first_line_indent = Pt(0) if heading else (size * 2 if indent else Pt(0))
        if align is not None:
            p.alignment = align
        run = p.add_run(text)
        run.font.size = size
        run.font.name = FONT_EN
        run._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
        if heading or (bold_first and i == 0):
            run.bold = True


# ============================================================
# 封面
# ============================================================

def fill_cover(doc):
    """只填课程名、上课时间、学年学期三项。

    姓名 / 学号 / 班级 / 任课教师 / 上课地点不填：这些是用户自己的信息，
    编一个写进正式交付文档就是错的。模板里的 *** 就是留给手写的占位。
    """
    for p in doc.paragraphs:
        t = p.text
        if "######" in t:
            for r in p.runs:
                if "######" in r.text:
                    r.text = r.text.replace("######", "数据采集")
        elif t.startswith("上课时间"):
            # 整个段落重写，保留原有下划线格式
            for r in list(p.runs)[1:]:
                r._element.getparent().remove(r._element)
            r = p.add_run("   2026.12.15 -2026.12.26  ")
            r.underline = True
            r.font.size = Pt(16)
            r.font.name = FONT_EN
            r._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
        elif "学年第" in t:
            for r in list(p.runs):
                r._element.getparent().remove(r._element)
            r = p.add_run("2026 —2027 学年第 1 学期")
            r.font.size = Pt(16)
            r.font.name = FONT_EN
            r._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)


def fill_summary(doc, tables, summary):
    """把总结写进 4 张横线表。

    模板给了 4 页横线表格，本意是手写。这里把每张表的 16 行合并成一整格，
    让文字自然流动——保留 16 行会让每段文字被强制切成一行一行，读起来是断的。
    用不到的末页整张表删掉，不留空白页。

    summary 由调用方传入（三份文档各有自己的总结），这里不读全局变量。
    """
    # 先把每张表合并成一个单元格
    merged = []
    for tb in tables:
        last = len(tb.rows) - 1
        cell = tb.cell(0, 0).merge(tb.cell(last, 0))
        cell.vertical_alignment = WD_ALIGN_VERTICAL.TOP
        merged.append(cell)

    # 单页容量实测 825 字（前 5 段 = 825 字仍是 1 页，第 6 段到 991 字就翻页）。
    # 这个数字比按行数算出来的 1200 字低得多，原因是每个段落末尾不满一行也占一整行。
    # 所以容量必须按真实段落结构测，不能用连续长文本测。
    #
    # 但只按字数控制还不够：同样的字数，段数越多、每段越短，浪费的行越多。
    # 850 字分成 3 段短的会溢出，825 字分成 5 段长的反而装得下。
    # 因此加第二个约束：一页最多 5 段。两个条件任一触发就翻页。
    #
    # 三份总结 1784~1952 字、12~14 段，按这两个约束都切成 3 页，
    # 每页 554~772 字、3~5 段，离两个上限都有余量。
    PER_PAGE = 780
    PER_PAGE_PARAS = 5
    total = sum(len(p) for p in summary)
    # 两个约束都要满足：字数和段数。取两者的最大值，否则按字数算出 2 页、
    # 段数却需要 3 页，第 3 页的内容会被硬塞进第 2 张表、把表撑破。
    n_pages = max(-(-total // PER_PAGE), -(-len(summary) // PER_PAGE_PARAS))
    n_pages = min(len(merged), max(1, n_pages))

    # 翻页条件用「这一页装不下了」，不是「到了平均值」。
    # 用平均值会把装得下的内容也推走：1335 字分 2 页，均分 668 字，
    # 第一页攒到 668 就翻页，剩下的 667 字明明装得下，却因为已经翻过页
    # 只能塞进第 2 张表，而第 1 张表空出来的地方留成了空白页。
    #
    # 小节标题不能单独留在页底：遇到标题时，把它和后面那一段绑成一组再判断。
    pages, cur, cur_len = [], [], 0
    i = 0
    while i < len(summary):
        group = [summary[i]]
        if summary[i].startswith("# ") and i + 1 < len(summary):
            group.append(summary[i + 1])
            i += 1
        i += 1
        glen = sum(len(g) for g in group)
        over = (cur_len + glen > PER_PAGE) or (len(cur) + len(group) > PER_PAGE_PARAS)
        if cur and len(pages) < n_pages - 1 and over:
            pages.append(cur)
            cur, cur_len = [], 0
        cur.extend(group)
        cur_len += glen
    if cur:
        pages.append(cur)

    for i, cell in enumerate(merged):
        blocks = pages[i] if i < len(pages) else []
        if blocks:
            write_cell(cell, blocks)
        else:
            # 多余的表整张删掉，连同它上面的标题与说明
            _drop_table_with_caption(doc, cell)

    return pages


def _drop_table_with_caption(doc, cell):
    """删掉空表及其上方标题、下方说明，避免留下空白页。

    标题必须整段精确匹配「课程设计个人总结」。用「含『总结』二字」判断会连
    上一张表的说明段一起删掉——那段写的是「课程设计个人总结包括内容总结和
    体会收获」，同样含这两个字，结果第 3 页的说明凭空消失。
    """
    TITLE = "课程设计个人总结"
    tbl = cell._tc.getparent().getparent()      # tc → tr → tbl
    to_remove = [tbl]

    # 向上：只删紧邻的标题段，且必须整段相等
    el = tbl
    for _ in range(2):
        p = el.getprevious()
        if p is None or not p.tag.endswith("}p"):
            break
        txt = "".join(t.text or "" for t in p.iter(qn("w:t"))).strip()
        if txt == TITLE:
            to_remove.append(p)
            el = p
        else:
            break

    # 向下：删说明段与空段，遇到下一个标题就停
    el = tbl
    for _ in range(2):
        nxt = el.getnext()
        if nxt is None or not nxt.tag.endswith("}p"):
            break
        txt = "".join(t.text or "" for t in nxt.iter(qn("w:t"))).strip()
        if txt.startswith("说明") or txt == "":
            to_remove.append(nxt)
            el = nxt
        else:
            break

    for e in to_remove:
        e.getparent().remove(e)


def fill_records(tables, records):
    """填 5 张记录表，每张两行 = 两天。

    模板行高是最小值（atLeast 4768/5370 twips，约 8.4cm / 9.5cm），
    内容超过时行会自己长高。两张表行加起来接近一页可用高度（20.6cm），
    所以只要某张表不是从页首开始，第二行就会被挤到下一页，
    结果是「一天一页」、最后一天丢掉。

    两件事一起做：每张表强制从新页开始（改它上面的标题段为 pageBreakBefore），
    行内加 cantSplit 防止单行被撕开。
    """
    idx = 0
    for tb in tables:
        _page_break_before_table(tb)
        for r in range(1, len(tb.rows)):
            if idx >= len(records):
                return idx
            date, day, blocks = records[idx]
            # 行内禁止分页：否则一行文字多出来就会把表撕成两页
            trPr = tb.rows[r]._tr.get_or_add_trPr()
            if trPr.find(qn("w:cantSplit")) is None:
                el = trPr.makeelement(qn("w:cantSplit"), {})
                trPr.append(el)
            # 日期列：模板是「20** .**.**」，整格重写
            c = tb.cell(r, 0)
            write_cell(c, [date], indent=False, align=WD_ALIGN_PARAGRAPH.CENTER)
            c.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            # 天次列模板已写好「第一天」…「第十天」，只调垂直居中
            tb.cell(r, 1).vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            # 内容列
            c = tb.cell(r, 2)
            c.vertical_alignment = WD_ALIGN_VERTICAL.TOP
            write_cell(c, blocks)
            idx += 1
    return idx


def _page_break_before_table(tb):
    """让每张记录表独占一页：表前加分页，表后不留空段。

    两个坑都踩过：
    - 只加分页（pageBreakBefore）→ 模板表后有一个空段，空段被推到新页后
      再触发一次分页，每张表占两页、中间夹一页空白（实测 16 页）。
    - 只用 keepNext → 前一张表没排满时，后一张表紧跟着排在同一页，
      第二行装不下就被挤到下一页，变成「一天一页」。

    所以：删掉表后的空段（分页不留余料），再给标题段加 pageBreakBefore。
    表高 17.9cm + 表头 0.8cm = 18.7cm，一页可用 20.6cm，装得下。
    """
    # 删掉表后的空段：分页后它会变成一页空白
    nxt = tb._tbl.getnext()
    while nxt is not None and nxt.tag.endswith("}p"):
        txt = "".join(t.text or "" for t in nxt.iter(qn("w:t")))
        if txt.strip():
            break
        after = nxt.getnext()
        nxt.getparent().remove(nxt)
        nxt = after

    # 标题段从新页开始
    el = tb._tbl.getprevious()
    while el is not None and not el.tag.endswith("}p"):
        el = el.getprevious()
    if el is None:
        return
    pPr = el.find(qn("w:pPr"))
    if pPr is None:
        pPr = el.makeelement(qn("w:pPr"), {})
        el.insert(0, pPr)
    if pPr.find(qn("w:pageBreakBefore")) is None:
        pPr.append(pPr.makeelement(qn("w:pageBreakBefore"), {}))


# ============================================================
# 主流程
# ============================================================

def build_one(role):
    """按角色生成一份完整的个人记录与总结。

    每份都从模板重新打开一次：三份文档必须各自独立、可单独打印装订，
    不能在一份 docx 里塞三个人的内容。
    """
    spec = record_content.VERSIONS[role]
    out = HERE / f"《数据采集》课程设计个人记录与总结-{role}.docx"

    doc = Document(str(TEMPLATE))
    fill_cover(doc)

    summary_tables = [doc.tables[i] for i in range(4)]
    record_tables = [doc.tables[i] for i in range(4, 9)]

    pages = fill_summary(doc, summary_tables, spec["summary"])
    n = fill_records(record_tables, spec["records"])

    doc.save(str(out))

    total = sum(len(p) for p in spec["summary"])
    counts = [sum(len(b) for b in blocks) for _, _, blocks in spec["records"]]
    print(f"[{role}] 总结 {total} 字 / {len(pages)} 页；记录 {n} 天，"
          f"每天 {min(counts)}~{max(counts)} 字")
    print(f"  已生成: {out.name}")
    return out


def build():
    if not TEMPLATE.exists():
        raise SystemExit(f"模板不存在: {TEMPLATE}")

    outs = [build_one(role) for role in record_content.VERSIONS]
    print(f"\n共 {len(outs)} 份，均为封面 + 个人总结 + 十天记录的完整版本。")


if __name__ == "__main__":
    build()

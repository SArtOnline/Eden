"""把 manual_content_a/b 里的内容块渲染成 Word 使用手册（A4 / 宋体正文 / 黑体标题 / 动态目录）。"""
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]          # ashare-lab
SHOTS = ROOT / "data" / "shots"
OUT = ROOT.parent / "A股量化终端 产品使用手册.docx"

TEXT_W = Cm(16)          # 版心宽度（A4 - 左右各 2.5cm）
BODY_PT = Pt(12)
SMALL_PT = Pt(10.5)
GRAY = "F2F2F2"


def set_font(run, cn, size, bold=False, color="000000", en="Times New Roman"):
    run.font.name = en
    run.font.size = size
    run.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)
    rpr = run._element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.append(fonts)
    fonts.set(qn("w:ascii"), en)
    fonts.set(qn("w:hAnsi"), en)
    fonts.set(qn("w:eastAsia"), cn)


def style_font(style, cn, size, bold=False, color="000000", en="Times New Roman"):
    style.font.name = en
    style.font.size = size
    style.font.bold = bold
    style.font.color.rgb = RGBColor.from_string(color)
    rpr = style.element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.append(fonts)
    fonts.set(qn("w:ascii"), en)
    fonts.set(qn("w:hAnsi"), en)
    fonts.set(qn("w:eastAsia"), cn)


def first_line_chars(p, chars=200):
    """真正的「首行缩进 2 字符」（firstLineChars 以百分之一字符为单位）。"""
    pPr = p._p.get_or_add_pPr()
    ind = pPr.find(qn("w:ind"))
    if ind is None:
        ind = OxmlElement("w:ind")
        pPr.append(ind)
    ind.set(qn("w:firstLineChars"), str(chars))
    ind.set(qn("w:firstLine"), str(int(chars / 100 * 240)))


def no_indent(p):
    pPr = p._p.get_or_add_pPr()
    ind = pPr.find(qn("w:ind"))
    if ind is None:
        ind = OxmlElement("w:ind")
        pPr.append(ind)
    for k in ("firstLineChars", "firstLine", "leftChars", "left", "hanging", "hangingChars"):
        if ind.get(qn("w:" + k)) is not None:
            del ind.attrib[qn("w:" + k)]
    ind.set(qn("w:firstLine"), "0")
    ind.set(qn("w:left"), "0")


def shade(cell, color=GRAY):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), color)
    tcPr.append(shd)


def table_borders(table, sz=6):
    tbl = table._tbl
    tblPr = tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement("w:" + edge)
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), str(sz))
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), "000000")
        borders.append(el)
    tblPr.append(borders)


def row_flags(table, header=True):
    for i, row in enumerate(table.rows):
        trPr = row._tr.get_or_add_trPr()
        cant = OxmlElement("w:cantSplit")
        trPr.append(cant)
        if header and i == 0:
            th = OxmlElement("w:tblHeader")
            trPr.append(th)


def add_field(p, instr, placeholder=""):
    r1 = p.add_run()
    fc1 = OxmlElement("w:fldChar")
    fc1.set(qn("w:fldCharType"), "begin")
    r1._r.append(fc1)
    r2 = p.add_run()
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = instr
    r2._r.append(it)
    r3 = p.add_run()
    fc3 = OxmlElement("w:fldChar")
    fc3.set(qn("w:fldCharType"), "separate")
    r3._r.append(fc3)
    r4 = p.add_run(placeholder)
    r4.font.size = SMALL_PT
    r5 = p.add_run()
    fc5 = OxmlElement("w:fldChar")
    fc5.set(qn("w:fldCharType"), "end")
    r5._r.append(fc5)


def page_number_start(section, start=1):
    sectPr = section._sectPr
    pg = sectPr.find(qn("w:pgNumType"))
    if pg is None:
        pg = OxmlElement("w:pgNumType")
        sectPr.append(pg)
    pg.set(qn("w:start"), str(start))


def footer_page_number(section):
    section.footer.is_linked_to_previous = False
    p = section.footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    no_indent(p)
    add_field(p, "PAGE", "1")


def build(blocks):
    doc = Document()

    # ---- 页面 ----
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    for m in ("top_margin", "bottom_margin", "left_margin", "right_margin"):
        setattr(sec, m, Cm(2.5))
    sec.header.is_linked_to_previous = False

    # ---- 样式 ----
    st = doc.styles
    style_font(st["Normal"], "宋体", BODY_PT)
    n = st["Normal"].paragraph_format
    n.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    n.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
    n.space_before = Pt(0)
    n.space_after = Pt(0)

    style_font(st["Title"], "黑体", Pt(18), bold=True)
    style_font(st["Subtitle"], "楷体", Pt(12))
    for name, size, pre, post in (("Heading 1", Pt(16), Pt(14), Pt(6)),
                                 ("Heading 2", Pt(14), Pt(11), Pt(5)),
                                 ("Heading 3", Pt(12), Pt(9), Pt(4))):
        s = st[name]
        style_font(s, "黑体", size, bold=True)
        pf = s.paragraph_format
        pf.space_before, pf.space_after = pre, post
        pf.keep_with_next = True
        pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
        pf.first_line_indent = Pt(0)
    style_font(st["Caption"], "宋体", SMALL_PT)
    cap = st["Caption"].paragraph_format
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cap.space_before, cap.space_after = Pt(4), Pt(8)
    cap.line_spacing_rule = WD_LINE_SPACING.SINGLE
    cap.first_line_indent = Pt(0)

    # ---- 封面 ----
    for _ in range(6):
        p = doc.add_paragraph()
        no_indent(p)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    no_indent(p)
    r = p.add_run("A 股量化终端（本地离线版）")
    set_font(r, "黑体", Pt(26), bold=True)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    no_indent(p)
    p.paragraph_format.space_before = Pt(12)
    r = p.add_run("产品使用手册")
    set_font(r, "黑体", Pt(20), bold=True)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    no_indent(p)
    p.paragraph_format.space_before = Pt(30)
    r = p.add_run("行情分析 · 策略回测 · 参数寻优 · 批量选股 · 自选股")
    set_font(r, "楷体", Pt(13))
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    no_indent(p)
    p.paragraph_format.space_before = Pt(160)
    r = p.add_run("适用版本：2026-12-22 构建（含 14 个回测策略 / 13 种选股模式）")
    set_font(r, "宋体", Pt(11))
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    no_indent(p)
    r = p.add_run("适用对象：单机自用、单用户、本机浏览器访问 http://127.0.0.1:8765")
    set_font(r, "宋体", Pt(11))

    # ---- 目录（独立一节，不编页码）----
    sec2 = doc.add_section(WD_SECTION.NEW_PAGE)
    p = doc.add_paragraph()
    no_indent(p)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(12)
    r = p.add_run("目　录")
    set_font(r, "黑体", Pt(16), bold=True)
    p = doc.add_paragraph()
    no_indent(p)
    p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
    add_field(p, 'TOC \\o "1-2" \\h \\z \\u', "（在 Word 中右键此处选择「更新域」，即可生成带页码的目录）")

    # ---- 正文（另起一节，页码从 1 开始）----
    sec3 = doc.add_section(WD_SECTION.NEW_PAGE)
    page_number_start(sec3, 1)
    footer_page_number(sec3)

    img_no = 0
    tbl_no = 0
    for block in blocks:
        kind = block[0]
        if kind == "h1":
            doc.add_paragraph(block[1], style="Heading 1")
        elif kind == "h2":
            doc.add_paragraph(block[1], style="Heading 2")
        elif kind == "h3":
            doc.add_paragraph(block[1], style="Heading 3")
        elif kind == "p":
            p = doc.add_paragraph()
            p.add_run(block[1].replace("\n", " "))
            first_line_chars(p)
        elif kind == "note":
            p = doc.add_paragraph()
            r = p.add_run(block[1].replace("\n", " "))
            set_font(r, "楷体", SMALL_PT)
            first_line_chars(p)
        elif kind == "bullets":
            for item in block[1]:
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Cm(0.74)
                p.paragraph_format.first_line_indent = Cm(-0.37)
                p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
                p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                p.add_run("· ")
                p.add_run(item)
        elif kind == "steps":
            for i, item in enumerate(block[1], 1):
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Cm(0.74)
                p.paragraph_format.first_line_indent = Cm(-0.37)
                p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
                p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                p.add_run(f"{i}. ")
                p.add_run(item)
        elif kind == "code":
            for line in block[1].split("\n"):
                p = doc.add_paragraph()
                no_indent(p)
                p.paragraph_format.left_indent = Cm(0.74)
                p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
                p.paragraph_format.space_after = Pt(2)
                r = p.add_run(line)
                set_font(r, "宋体", SMALL_PT, en="Consolas")
        elif kind == "img":
            path, caption = block[1], block[2]
            img_no += 1
            p = doc.add_paragraph()
            no_indent(p)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(4)
            p.paragraph_format.keep_with_next = True
            p.add_run().add_picture(str(SHOTS / path), width=TEXT_W)
            c = doc.add_paragraph(style="Caption")
            c.add_run(f"图{img_no}　{caption}")
        elif kind == "table":
            caption, headers, rows, aligns = block[1], block[2], block[3], block[4]
            tbl_no += 1
            c = doc.add_paragraph(style="Caption")
            c.paragraph_format.space_after = Pt(4)
            c.paragraph_format.keep_with_next = True
            c.add_run(f"表{tbl_no}　{caption}")
            t = doc.add_table(rows=1, cols=len(headers))
            t.style = doc.styles["Table Grid"]
            t.alignment = WD_TABLE_ALIGNMENT.CENTER
            t.autofit = True
            table_borders(t)
            hdr = t.rows[0]
            for i, h in enumerate(headers):
                cell = hdr.cells[i]
                cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                shade(cell)
                p = cell.paragraphs[0]
                no_indent(p)
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
                p.paragraph_format.space_before = Pt(2)
                p.paragraph_format.space_after = Pt(2)
                r = p.add_run(h)
                set_font(r, "宋体", SMALL_PT, bold=True)
            for row in rows:
                cells = t.add_row().cells
                for i, val in enumerate(row):
                    cell = cells[i]
                    cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                    p = cell.paragraphs[0]
                    no_indent(p)
                    al = aligns[i] if i < len(aligns) else "l"
                    p.alignment = {"l": WD_ALIGN_PARAGRAPH.LEFT,
                                   "r": WD_ALIGN_PARAGRAPH.RIGHT,
                                   "c": WD_ALIGN_PARAGRAPH.CENTER}[al]
                    p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
                    p.paragraph_format.space_before = Pt(2)
                    p.paragraph_format.space_after = Pt(2)
                    r = p.add_run(str(val))
                    set_font(r, "宋体", SMALL_PT)
            row_flags(t)
            tail = doc.add_paragraph()
            no_indent(tail)
            tail.paragraph_format.space_after = Pt(6)

    doc.save(OUT)
    return OUT, img_no, tbl_no


if __name__ == "__main__":
    import manual_content_a as A
    import manual_content_b as B

    path, n_img, n_tbl = build(A.BLOCKS + B.BLOCKS)
    print(f"已生成：{path}（图 {n_img} 张，表 {n_tbl} 个）")

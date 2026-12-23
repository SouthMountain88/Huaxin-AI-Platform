"""Document layout and bounded page evidence. Only run in the office worker."""

import io
import re
from pathlib import Path
from zipfile import ZipFile


def evidence(folder, index, source, blocks):
    """Bind the extracted text to actual page counts before any planning call."""
    suffix = Path(source["name"]).suffix.lower()
    if suffix not in {".pptx", ".pdf"}:
        return []
    original = folder / f"s{index}"
    if "blocks" in source:
        return [[source["name"], "仅有解析片段，无法核对原始页数或版式。请对照原件复核。", None]]
    is_pdf = suffix == ".pdf"
    if is_pdf:
        import pypdfium2 as pdfium

        with pdfium.PdfDocument(original) as pdf:
            count = len(pdf)
    else:
        from defusedxml.ElementTree import fromstring

        with ZipFile(original) as package:
            root = fromstring(package.read("ppt/presentation.xml"), forbid_dtd=True)
            count = len(root.findall(".//{*}sldId"))
    by_page = {}
    for tag, body in blocks:
        key = tag.split(" · 片段")[0]
        by_page[key] = by_page.get(key, "") + body
    rows = []
    for i in range(1, count + 1):
        tag = f"第 {i} 页" if is_pdf else f"幻灯片 {i}"
        scanned = tag + " · OCR" in by_page
        text = by_page.get(tag + " · OCR" if scanned else tag, "").strip()
        text = "\n".join(text.splitlines())
        if not text or "此页无可识别文字" in text:
            raise CoverageError("missing_source_page")
        if scanned and (len(re.findall(r"\w", text)) < 8 or "\ufffd" in text):
            raise CoverageError("ocr_review_required")
        label = f"{source['name']}  ·  {tag}"
        if scanned:
            label += "  ·  OCR 识别，请对照原页核实文字和数字"
        rows.append([label, text, [index, i] if is_pdf else None])
    return rows


class CoverageError(ValueError):
    pass


def role(line):
    if re.match(r"^(?:#{1,4} |第\d+页  )", line):
        return "Heading 1"
    if re.fullmatch(r"[一二三四五六七八九十]+、.{1,34}", line):
        return "Heading 1"
    if line.startswith("• "):
        return "List Bullet"
    return "Normal"


def preview(path, number):
    import pypdfium2 as pdfium

    with pdfium.PdfDocument(path) as pdf:
        page = pdf[number - 1]
        try:
            w, h = page.get_size()
            if min(w, h) < 1 or max(w, h) > 4500:
                raise ValueError
            bitmap = page.render(scale=min(2, 1100 / max(w, h)))
            try:
                buf = io.BytesIO()
                bitmap.to_pil().convert("RGB").save(buf, "JPEG", quality=80)
                buf.seek(0)
                return buf, w, h
            finally:
                bitmap.close()
        finally:
            page.close()


def answer_rows(lines):
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if (
            line.startswith("|")
            and line.endswith("|")
            and i < len(lines)
            and re.fullmatch(r"\|(?:\s*:?-{3,}:?\s*\|)+", lines[i])
        ):
            rows = [[v.strip() for v in line[1:-1].split("|")]]
            if 1 <= len(rows[0]) <= 10:
                i += 1
                while (
                    i < len(lines)
                    and lines[i].startswith("|")
                    and lines[i].endswith("|")
                    and lines[i].count("|") == len(rows[0]) + 1
                ):
                    rows.append([v.strip() for v in lines[i][1:-1].split("|")])
                    i += 1
                yield rows
                continue
        yield line


def word(dest, draft):
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.4)
    section.top_margin = section.bottom_margin = Cm(2.45)
    for key, size, color in (
        ("Normal", 11, "223448"),
        ("Title", 23, "133A63"),
        ("Heading 1", 15, "145F93"),
        ("Heading 2", 12, "145F93"),
        ("Header", 9, "426489"),
        ("Footer", 9, "426489"),
        ("List Bullet", 11, "223448"),
    ):
        style = doc.styles[key]
        style.font.name = "Calibri"
        fonts = style.element.get_or_add_rPr().rFonts
        fonts.set(qn("w:eastAsia"), "Noto Sans CJK SC")
        fonts.attrib.pop(qn("w:eastAsiaTheme"), None)
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(color)
        style.paragraph_format.line_spacing = 1.38
        style.paragraph_format.space_after = Pt(7)
    doc.core_properties.title = draft["title"]
    doc.core_properties.author = "华芯 AI"
    section.header.paragraphs[0].text = "华芯 AI     /     办公文档"
    footer = section.footer.paragraphs[0]
    footer.alignment = 2
    footer.add_run("页码    ")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    doc.add_heading(draft["title"], 0)
    for line in answer_rows(draft["paragraphs"]) if draft.get("answer") else draft["paragraphs"]:
        if isinstance(line, list):
            table = doc.add_table(rows=0, cols=len(line[0]))
            table.style = "Light Shading Accent 1"
            for row in line:
                for value, cell in zip(row, table.add_row().cells, strict=True):
                    cell.text = value
            continue
        line = line.replace("\r\n", "\n").replace("\r", "\n")
        style = role(line)
        doc.add_paragraph(line[2:] if style == "List Bullet" else line, style=style)
    for i, (label, text, ref) in enumerate(draft.get("evidence", [])):
        if i == 0:
            doc.add_heading("来源核对", 1).paragraph_format.page_break_before = not draft.get(
                "transcription"
            )
        doc.add_heading(label, 2).paragraph_format.page_break_before = bool(i and ref)
        if ref:
            buf, w, h = preview(dest.parent / f"s{ref[0]}", ref[1])
            doc.add_paragraph(text)
            doc.add_picture(buf, width=Cm(min(15, 10 * w / h)))
            doc.paragraphs[-1].alignment = 1
        else:
            table = doc.add_table(rows=0, cols=2)
            table.style = "Light Shading Accent 1"
            table.columns[0].width = Cm(2.5)
            table.columns[1].width = Cm(13.7)
            for n, line in enumerate(["原文摘录（仅文字）", *text.split("\n")]):
                a, b = table.add_row().cells
                a.text, b.text = str(n) if n else "行号", line
    doc.save(dest)


def verify_word(path, draft):
    from docx import Document

    doc = Document(path)
    expected = [
        draft["title"],
        *[s[2:] if role(s) == "List Bullet" else s for s in draft["paragraphs"]],
    ]
    tables = iter(doc.tables)
    if draft.get("answer"):
        expected = [draft["title"]]
        for part in answer_rows(draft["paragraphs"]):
            if isinstance(part, list):
                if [[cell.text for cell in row.cells] for row in next(tables).rows] != part:
                    raise ValueError
            else:
                expected.append(part[2:] if role(part) == "List Bullet" else part)
    images = 0
    for i, (label, text, ref) in enumerate(draft.get("evidence", [])):
        if i == 0:
            expected.append("来源核对")
        expected.append(label)
        if ref:
            expected.extend([text, ""])
            images += 1
        else:
            table = next(tables)
            if [r.cells[1].text for r in table.rows[1:]] != text.split("\n"):
                raise ValueError
    if (
        len(doc.inline_shapes) != images
        or next(tables, None) is not None
        or [p.text for p in doc.paragraphs]
        != [s.replace("\r\n", "\n").replace("\r", "\n") for s in expected]
    ):
        raise ValueError

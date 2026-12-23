"""Native widescreen HIMC layouts. Runs only in the bounded office worker."""

import io
import json
import posixpath
import re
from decimal import Decimal
from itertools import combinations
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree as ET
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Pt

from app.gateway.extract import extract

from .capacity import OUTPUT_BYTES
from .layout import fit, layout_kind, rows

FONT = "Noto Sans CJK SC"
def brand_logo():
    root = Path(__file__).resolve().parents[2]
    if (root / "serve.py").is_file():
        return root / "ui/brand/himc.png"
    return root.parent / "frontend/public/brand/himc.png"


COLORS = {
    "商务": ("16335E", "075DAD", "FFFFFF"),
    "培训": ("123849", "006D72", "F6FAF8"),
    "科技": ("112E57", "1757C8", "F2F7FF"),
}
RGB = RGBColor.from_string


def ensure(ok):
    if not ok:
        raise ValueError("slide quality")


def text(slide, x, y, w, h, body, size, color, bold=False, align=PP_ALIGN.LEFT, name="body"):
    ensure(x >= 0 and y >= 0 and x + w <= 960 and y + h <= 540)
    # Reserve width for CJK glyphs; never let PowerPoint silently shrink the text.
    size = fit(body, w, h, size, min(size, 18 if name == "title" else 16))
    ensure(size is not None)
    box = slide.shapes.add_textbox(Pt(x), Pt(y), Pt(w), Pt(h))
    box.name = name
    frame = box.text_frame
    frame.margin_top = frame.margin_bottom = frame.margin_left = frame.margin_right = 0
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = frame.paragraphs[0]
    p.alignment = align
    p.space_before = p.space_after = Pt(0)
    p.line_spacing = Pt(size * 1.26)
    r = p.add_run()
    r.text = body
    r.font.name = FONT
    r.font.size = Pt(size)
    r.font.bold = bold
    r.font.color.rgb = RGB(color)
    return box


def values(stats):
    return [
        ("样本数", str(stats["count"])),
        ("合计", stats["sum"]),
        ("平均值", stats["mean"]),
        ("最小值", stats["min"]),
        ("最大值", stats["max"]),
    ]


def exhibit(slide, kind, stats, ink, accent):
    vals = values(stats)
    ensure(all(len(x) <= 14 for _, x in vals))
    col = stats["column"]
    ensure(len(col) <= 40)
    if kind == "table":
        table = slide.shapes.add_table(6, 2, Pt(56), Pt(174), Pt(848), Pt(276)).table
        table.columns[0].width = Pt(280)
        table.columns[1].width = Pt(568)
        table.rows[0].height = Pt(62)
        for i, row in enumerate([("统计项目", col), *vals]):
            for j, value in enumerate(row):
                cell = table.cell(i, j)
                cell.text = value
                cell.fill.solid()
                cell.fill.fore_color.rgb = RGB(ink if not i else "E9F1FA" if i % 2 else "FFFFFF")
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                p = cell.text_frame.paragraphs[0]
                p.alignment = PP_ALIGN.RIGHT if j else PP_ALIGN.LEFT
                p.font.name = FONT
                p.font.size = Pt(16 if len(value) > 25 else 18)
                p.font.color.rgb = RGB("FFFFFF" if not i else ink)
        return
    if kind == "metric":
        for i, (name, v) in enumerate(vals[:3]):
            x = 55 + 295 * i
            text(slide, x, 207, 260, 46, name, 20, ink)
            text(slide, x, 255, 260, 90, v, min(46, 240 // len(v)), accent, True)
        text(slide, 55, 389, 850, 50, col + "   ·   " + stats["range"], 18, ink)
        return
    series = CategoryChartData()
    points = stats.get("series") or [
        ("最小值", vals[3][1]),
        ("平均值", vals[2][1]),
        ("最大值", vals[4][1]),
    ]
    series.categories = [v[0] for v in points]
    series.add_series(stats.get("series_name", col), [Decimal(v[1]) for v in points])
    chart = slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Pt(55), Pt(174), Pt(850), Pt(294), series
    ).chart
    chart.has_legend = False
    chart.value_axis.has_major_gridlines = False
    chart.has_title = False
    chart.font.name = FONT
    chart.font.size = Pt(15)
    plot = chart.plots[0]
    plot.gap_width = 85
    plot.has_data_labels = True
    plot.data_labels.font.size = Pt(16)
    plot.data_labels.font.bold = True
    digits = max(2, *[max(0, -Decimal(vals[i][1]).as_tuple().exponent) for i in [3, 2, 4]])
    plot.data_labels.number_format = "0." + "0" * digits
    for point, color in zip(
        plot.series[0].points, (["7795B8", accent, ink] * 4)[: len(points)], strict=True
    ):
        point.format.fill.solid()
        point.format.fill.fore_color.rgb = RGB(color)


def first_picture(path):
    from docx import Document
    from PIL import Image, ImageOps

    from app.gateway.extract import LIMIT

    doc = Document(path)
    embed = doc.inline_shapes[0]._inline.graphic.graphicData.pic.blipFill.blip.embed
    blob = doc.part.related_parts[embed].blob
    with Image.open(io.BytesIO(blob)) as im:
        ensure(im.format in {"PNG", "JPEG"} and im.width * im.height <= LIMIT["pixels"])
        img = ImageOps.exif_transpose(im).convert("RGB")
        img.thumbnail((1400, 1100))
        buf = io.BytesIO()
        img.save(buf, "PNG")
        buf.seek(0)
        scale = min(392 / img.width, 308 / img.height)
        return buf, img.width * scale, img.height * scale


def compose(dest, draft, sources):
    plan = draft["deck"]
    pres = Presentation()
    pres.slide_width, pres.slide_height = Pt(960), Pt(540)
    pres.core_properties.title = plan["title"]
    pres.core_properties.author = "华芯 AI"
    ink, accent, paper = COLORS[plan["style"]]
    for index, p in enumerate(
        [{"kind": "cover", "title": plan["title"], "points": []}, *plan["pages"]], 1
    ):
        slide = pres.slides.add_slide(pres.slide_layouts[6])
        pts = p["points"]
        kind = layout_kind(p["kind"], pts)
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = RGB(ink if kind == "section" else paper)
        notes = p.get("notes", "")
        if p.get("sources"):
            notes += "\n来源：" + "、".join(sources[i - 1]["name"] for i in p["sources"])
        if notes:
            slide.notes_slide.notes_text_frame.text = notes
        if kind == "section":
            text(
                slide,
                58,
                155,
                845,
                115,
                p["title"],
                30 if len(p["title"]) > 44 else 36,
                "FFFFFF",
                True,
                name="title",
            )
            text(slide, 60, 284, 840, 82, pts[0], 21, "D4EAFF")
        else:
            slide.shapes.add_picture(
                str(brand_logo()), Pt(56), Pt(40 if index == 1 else 22), height=Pt(71 if index == 1 else 34)
            )
            if index == 1:
                text(slide, 56, 168, 850, 135, p["title"], 42, ink, True, name="title")
                text(slide, 58, 308, 845, 74, plan["audience"], 22, accent)
                continue
            text(slide, 56, 65, 850, 58, p["title"], 30, ink, True, name="title")
            if kind in {"chart", "metric", "table"}:
                text(slide, 56, 125, 848, 46, pts[0], 18, accent)
                exhibit(slide, kind, draft["stats"], ink, accent)
            elif kind == "compare":
                for i, value in enumerate(pts):
                    label, _, detail = value.partition("：")
                    x = 56 + i * 448
                    text(slide, x, 175, 391, 95, label, 24, accent, True)
                    if detail:
                        text(slide, x, 271, 390, 150, detail, 21, ink)
            elif kind == "process":
                step = 850 // len(pts)
                for i, value in enumerate(pts):
                    x = 56 + i * step
                    text(slide, x, 184, step - 48, 68, str(i + 1).zfill(2), 34, accent, True)
                    text(slide, x, 260, step - 36, 120, value, 20, ink)
                    if i < len(pts) - 1:
                        text(slide, x + step - 40, 190, 39, 47, "→", 24, accent)
            elif kind == "image":
                idx = p["sources"][0] - 1
                ensure(
                    sources[idx]["name"].lower().endswith(".docx") and "blocks" not in sources[idx]
                )
                buf, w, h = first_picture(dest.parent / f"s{idx}")
                slide.shapes.add_picture(
                    buf, Pt(704 - w / 2), Pt(308 - h / 2), width=Pt(w), height=Pt(h)
                )
                size, heights = rows(pts, 411, 312, 19)
                top = 154
                for value, h in zip(pts, heights, strict=True):
                    text(slide, 56, top, 411, h - 4, value, size, ink)
                    top += h
            else:
                summary = kind == "summary"
                width = 850 if summary else 758
                size, heights = rows(pts, width, 312, 24 if summary else 23)
                top = 148
                for i, (value, h) in enumerate(zip(pts, heights, strict=True)):
                    if not summary:
                        text(slide, 57, top, 74, h - 4, f"{i + 1:02d}", size, accent, True)
                    text(
                        slide,
                        56 if summary else 141,
                        top,
                        width,
                        h - 4,
                        value,
                        size,
                        ink,
                        summary and i == 0,
                    )
                    top += h
        color = "FFFFFF" if kind == "section" else accent
        footer = plan["title"] if len(plan["title"]) <= 54 else "华芯 AI"
        if p.get("sources"):
            names = "、".join(sources[i - 1]["name"] for i in p["sources"])
            footer += "    ·    来源 " + (names if len(names) + len(footer) <= 51 else "见备注")
        text(slide, 56, 494, 775, 25, footer, 12, color, name="footer")
        text(slide, 846, 494, 58, 25, f"{index:02d}", 13, color, True, PP_ALIGN.RIGHT, "page")
    pres.save(dest)


def revise(src, dest, action):
    op, n, *args = action
    with ZipFile(src) as z, ZipFile(dest, "x", ZIP_DEFLATED) as out:
        changed = {}
        root = "ppt/presentation.xml"

        def read(path):
            return ET.fromstring(
                z.read(path), parser=ET.XMLParser(resolve_entities=False, no_network=True)
            )

        def write(path, node):
            changed[path] = ET.tostring(
                node, encoding="UTF-8", xml_declaration=True, standalone=True
            )

        tree = read(root)
        order = tree.find("{*}sldIdLst")
        targets = {
            r.get("Id"): posixpath.normpath(posixpath.join("ppt", r.get("Target"))).lstrip("/")
            for r in read("ppt/_rels/presentation.xml.rels")
        }

        def part(item):
            return targets[next(v for k, v in item.attrib.items() if k.endswith("}id"))]

        ensure(1 <= int(n) <= len(order))
        item = order[int(n) - 1]
        if op == "move":
            position = int(args[0])
            ensure(1 <= position <= len(order) and position != int(n))
            order.remove(item)
            order.insert(position - 1, item)
            write(root, tree)
            for i, sid in enumerate(order, 1):
                path = part(sid)
                node = read(path)
                for sp in node.findall(".//{*}sp"):
                    if sp.find("{*}nvSpPr/{*}cNvPr").get("name") == "page":
                        t = sp.find(".//{*}t")
                        if (
                            t is not None
                            and t.text
                            and re.fullmatch(r"\d{2}", t.text)
                            and t.text != f"{i:02d}"
                        ):
                            t.text = f"{i:02d}"
                            write(path, node)
        else:
            path = part(item)
            node = read(path)
            matches = []
            for sp in node.findall(".//{*}sp"):
                name = sp.find("{*}nvSpPr/{*}cNvPr").get("name")
                tag = sp.find("{*}nvSpPr/{*}nvPr/{*}ph")
                title = (
                    name == "title" or tag is not None and tag.get("type") in {"title", "ctrTitle"}
                )
                runs = sp.findall(".//{*}t")
                if op == "title" and title and len(runs) == 1:
                    matches += runs
                if op == "replace" and name not in {"page", "footer"}:
                    matches += [r for r in runs if r.text == args[0]]
            ensure(len(matches) == 1 and args[-1].strip() and args[-1] != matches[0].text)
            ensure(op == "title" or len(args[-1]) <= max(len(args[0]), 18))
            matches[0].text = args[-1]
            write(path, node)
        for name in z.namelist():
            out.writestr(name, changed[name] if name in changed else z.read(name))


def build(folder, draft):
    dest = folder / "out.pptx"
    if "edit" in draft:
        revise(folder / "s0", dest, draft["edit"])
    else:
        compose(dest, draft, json.loads((folder / "input.json").read_text("utf8"))["sources"])


def check(folder, draft, export):
    from app.office.tools import check_package

    path = folder / "out.pptx"
    ensure(0 < path.stat().st_size <= OUTPUT_BYTES)
    extract("deck.pptx", path.read_bytes())
    with ZipFile(path) as z:
        check_package(z, "pptx")
    pres = Presentation(path)
    if "deck" in draft:
        deck = draft["deck"]
        ensure(
            len(pres.slides) == 1 + len(deck["pages"])
            and pres.slide_width * 9 == pres.slide_height * 16
        )
        for s, p in zip(pres.slides, [deck, *deck["pages"]], strict=True):
            ensure(any(o.name == "title" and o.text == p["title"] for o in s.shapes))

            for shape in s.shapes:
                ensure(
                    shape.left >= 0
                    and shape.top >= 0
                    and shape.left + shape.width <= pres.slide_width
                    and shape.top + shape.height <= pres.slide_height
                )
            for a, b in combinations(s.shapes, 2):
                # Generated layouts have no overlaid shapes. Keep click targets independent.
                ensure(
                    a.left + a.width <= b.left
                    or b.left + b.width <= a.left
                    or a.top + a.height <= b.top
                    or b.top + b.height <= a.top
                )
            if p.get("kind") == "chart":
                chart = next(o.chart for o in s.shapes if o.has_chart)
                ensure(
                    list(chart.series[0].values)
                    == (
                        [float(v[1]) for v in draft["stats"]["series"]]
                        if "series" in draft["stats"]
                        else [float(draft["stats"][k]) for k in ["min", "mean", "max"]]
                    )
                )
            if p.get("kind") == "table":
                t = next(o.table for o in s.shapes if o.has_table)
                ensure(
                    [t.cell(i, 1).text for i in range(1, 6)]
                    == [v for _, v in values(draft["stats"])]
                )
    if export:
        import pypdfium2 as pdfium

        pdf = folder / "out.pdf"
        ensure(0 < pdf.stat().st_size <= OUTPUT_BYTES)
        with pdfium.PdfDocument(pdf) as doc:
            ensure(len(doc) == len(pres.slides))
            for i, slide in enumerate(pres.slides):
                page = doc[i]
                textpage = page.get_textpage()
                content = "".join(textpage.get_text_bounded().split())
                ensure(
                    content
                    and abs(
                        page.get_width() / page.get_height() - pres.slide_width / pres.slide_height
                    )
                    < 0.01
                )
                for shape in slide.shapes:
                    if shape.has_text_frame:
                        ensure("".join(shape.text.split()) in content)
                    elif shape.has_table:
                        for cell in shape.table.iter_cells():
                            ensure("".join(cell.text.split()) in content)
                    elif shape.has_chart and draft.get("stats"):
                        for key in ("min", "mean", "max"):
                            ensure(draft["stats"][key] in content)
                textpage.close()
                page.close()

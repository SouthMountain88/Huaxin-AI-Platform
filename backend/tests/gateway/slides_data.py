"""Synthetic office inputs and local model responses. No customer records."""

from docx import Document
from openpyxl import Workbook

from app.office.rendering import pdf


def page(kind, title, *points, notes=""):
    return {"kind": kind, "title": title, "points": list(points), "notes": notes}


def deck(title, audience, style, *pages):
    return {"title": title, "audience": audience, "style": style, "pages": list(pages)}


def materials(folder):
    doc = Document()
    doc.add_heading("报修系统的处理流程", 0)
    doc.add_paragraph("员工提交设备编号、异常时间和现象。系统先检查必填字段，缺项返回给提交人。")
    doc.add_paragraph(
        "校验通过后生成工单编号，按设备所在区域分派。负责人在原工单更新进展，员工复核后关闭。"
    )
    doc.add_paragraph("相同事件再次提交时，利用提交标识返回原工单，避免重复派单。")
    import io
    import os
    from pathlib import Path

    import pypdfium2 as pdfium
    from docx.shared import Inches
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas

    buf = io.BytesIO()
    font = Path(os.getenv("SYSTEMROOT", "C:/Windows")) / "Fonts/NotoSansSC-VF.ttf"
    pdfmetrics.registerFont(
        TTFont(
            "Sample",
            str(font if font.exists() else "/usr/local/share/fonts/NotoSansSC-Regular.ttf"),
        )
    )
    form = Canvas(buf, pagesize=(380, 275))
    for i, line in enumerate(
        [
            "报修单   HX-026  （示例）",
            "设备编号     TEST-08",
            "发生时间     09:30",
            "异常现象     指示灯熄灭",
            "处理状态     等待员工复核",
        ]
    ):
        form.setFont("Sample", 22 if not i else 18)
        form.setFillColorRGB(0.09, 0.22, 0.38)
        form.setStrokeColorRGB(0.09, 0.22, 0.38)
        form.setLineWidth(0.4)
        form.drawString(26, 227 - i * 46, line, mode=2)
    form.save()
    with pdfium.PdfDocument(buf.getvalue()) as pdfdoc:
        bmp = pdfdoc[0].render(scale=2)
        image = io.BytesIO()
        bmp.to_pil().save(image, "PNG")
        bmp.close()
        doc.add_picture(image, width=Inches(5))
    doc.save(folder / "flow.docx")
    doc = Document()
    doc.add_heading("部门工作记录", 0)
    doc.add_paragraph(
        "本期统一报修模板，试行交接清单，建立未结工单台账。原来交接靠口头说明，现在按工单编号核对状态和责任人。"
    )
    doc.add_paragraph("仍有工单未写明复核结果。下期由值班负责人抽查记录。")
    doc.save(folder / "work.docx")
    pdf(
        folder / "review.pdf",
        "复盘纪要",
        [
            "报修时补充设备编号、发生时间和现象。",
            "交接时明确负责人，复核后记录结果。",
            "下期请部门确认每周抽查的负责人和反馈时间。",
        ],
    )
    b = Workbook()
    s = b.active
    s.title = "模拟订单"
    s.append(["订单", "金额（元）"])
    for i, v in enumerate([1200, 1650, 1950, 2400, 2800, 3200], 1):
        s.append([f"TEST-{i}", v])
    b.save(folder / "sales.xlsx")


plans = {
    "safety": deck(
        "新员工安全培训",
        "入职员工与带教人员  ·  模拟演练",
        "培训",
        page(
            "agenda",
            "今天练习三件事",
            "入场前确认防护要求",
            "发现异常时向谁报告",
            "撤离后在哪里签到",
        ),
        page(
            "section", "入场前先与带教人员确认", "演练使用模拟场地，实际安排以现场标识和制度为准。"
        ),
        page(
            "point",
            "进入实训区前要确认什么",
            "请带教人员指出允许进入的区域和边界。",
            "按现场标识确认应穿戴的防护用品。",
            "未获操作授权时，只在指定位置观察。",
        ),
        page(
            "compare",
            "报告时说清观察到的现象",
            "信息不足：那边好像有点问题。",
            "可供核查：实训区入口的指示灯熄灭了，我在入口外等候。",
            notes="请学员说出例句包含的地点、现象和本人位置。",
        ),
        page(
            "process",
            "听到演练警报后如何集合",
            "按现场指引撤离",
            "到指定位置集合",
            "向带教人员报到",
            "核对签到记录",
        ),
        page(
            "point",
            "演练结束前核对签到表",
            "核对姓名、所属班组和日期。",
            "本人签名后，将记录交给带教人员。",
            "发现人员未到时，立即告知现场负责人。",
        ),
        page(
            "summary",
            "离场前请独立回答",
            "哪里可以进入，哪些操作需要授权？",
            "发现异常时，怎样说明地点和现象？",
            "集合后，怎样确认自己已完成签到？",
        ),
    ),
    "work": deck(
        "部门工作总结",
        "部门例会  ·  合成工作记录",
        "商务",
        page(
            "agenda",
            "本期工作围绕工单交接展开",
            "统一员工报修时填写的内容",
            "明确交接记录和责任人",
            "讨论未结事项的复核安排",
        ),
        page(
            "point",
            "报修模板统一了三项信息",
            "设备编号用来定位发生异常的设备。",
            "发生时间便于定位相应的记录。",
            "现象描述供接手人员核查。",
        ),
        page(
            "compare",
            "交接清单让未结事项有据可查",
            "原先：交接口头说明，接班人需要逐项追问。",
            "试行后：按工单编号逐项核对状态和责任人。",
        ),
        page(
            "process",
            "未结工单如何交接",
            "查找工单编号",
            "核对当前状态",
            "确认负责人",
            "记录复核结果",
        ),
        page(
            "section", "复核结果仍有缺项", "部分记录没有写明复核结果，不能直接据此判断问题已解决。"
        ),
        page(
            "point",
            "下期由值班负责人抽查",
            "按台账抽取未结工单，检查责任人是否明确。",
            "对照原始记录，标出缺少复核结果的条目。",
            "将待补内容反馈给相应负责人。",
        ),
        page(
            "summary",
            "例会需要确认两项安排",
            "明确每周由哪位值班负责人抽查。",
            "约定抽查结果的反馈时间。",
        ),
    ),
    "sales": deck(
        "订单金额分析",
        "经营分析例会  ·  合成订单样本",
        "商务",
        page(
            "agenda",
            "分析范围与口径",
            "按订单金额列统计有效记录。",
            "金额单位为元，空白单元格不计入样本。",
            "本次只看金额分布，不推断时间趋势。",
        ),
        page("metric", "订单金额概览", "合计反映样本金额总量，均值按有效记录计算。"),
        page("chart", "订单金额的范围与均值", "各柱表示同批订单的金额统计值，单位为元。"),
        page("table", "核对各项统计结果", "样本数按笔计，其余各项按元计。"),
        page(
            "compare",
            "如何使用这些结果",
            "可直接核对：订单金额的汇总结果与取值范围。",
            "暂时无法判断：客户差异、订单变化原因及后续趋势。",
        ),
        page(
            "summary",
            "复核建议",
            "回查金额较高和较低的订单记录。",
            "对照原表逐笔核验单位和录入内容。",
            "分析趋势前，先补充订单日期。",
        ),
    ),
    "tech": deck(
        "设备报修系统处理流程",
        "技术介绍  ·  合成流程示例",
        "科技",
        page(
            "image",
            "员工提交报修后如何跟进",
            "系统先核对材料，再按区域分派。",
            "员工可以用工单编号跟进处理进度。",
        ),
        page(
            "process",
            "一张工单如何流转",
            "提交异常信息",
            "检查必填字段",
            "按区域派单",
            "员工复核关闭",
        ),
        page(
            "compare",
            "必填字段决定下一步",
            "有缺项：将缺少的字段返回给提交人。",
            "字段齐全：生成工单编号，按设备所在区域派单。",
        ),
        page(
            "point",
            "重复提交如何避免重复派单",
            "系统用提交标识识别同一次提交。",
            "重复提交时返回原工单。",
            "负责人在原工单上持续更新进展。",
        ),
        page(
            "summary",
            "核对工单是否完成",
            "报修记录包含设备编号、异常时间和现象。",
            "进度更新保留在同一工单。",
            "员工复核处理结果后关闭工单。",
        ),
    ),
}
for name, plan in plans.items():
    if name != "safety":
        for i, p in enumerate(plan["pages"]):
            p["sources"] = [[1], [2], [1], [1, 2], [1], [1, 2], [2]][i] if name == "work" else [1]

"""Entirely synthetic handbook. No files are read from the workstation."""

import io

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas


def handbook(pages=61, repeat=13):
    b = io.BytesIO()
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    pdf = Canvas(b, pageCompression=1, invariant=1)
    for page in range(1, pages + 1):
        pdf.setFont("STSong-Light", 12)
        title = {
            1: "云杉公司员工手册 2026 年版（合成样本）",
            2: "目录 入职规范 工作时间 福利假期 交通与出差",
            53: "第九章 差旅报销",
            54: "第十章 办公安全",
        }.get(page, f"工作制度与流程 {page}")
        pdf.drawString(35, 792, title)
        if page == 53:
            pdf.drawString(35, 769, "夜间交通补贴标准为每人每天 87 元，凭车票登记。")
        for n in range(repeat):
            pdf.drawString(
                35,
                742 - n * 18,
                f"第{page}页第{n + 1}条 员工应在规定时间内办理考勤手续，部门负责人按周核对登记记录。",
            )
        pdf.showPage()
    pdf.save()
    return b.getvalue()

"""Publish one deterministic fact set. Only server-owned formulas enter Calc."""

import json
from datetime import date
from decimal import Decimal as D

import xlsxwriter
from openpyxl import load_workbook

from . import rendering
from .sheets import Query, compute, need, pct


def audit(folder, checks):
    with xlsxwriter.Workbook(folder / "audit.xlsx", {"in_memory": True}) as book:
        w = book.add_worksheet()
        start = 0
        for i, (op, values, *_) in enumerate(checks):
            for j, v in enumerate(values, start):
                w.write_number(j, 0, float(v))
            w.write_formula(i, 1, f"={op}(A{start + 1}:A{start + len(values)})", None, "")
            start += len(values)


def confirm(folder):
    book = load_workbook(folder / "checked.xlsx", data_only=True, read_only=True)
    try:
        wanted = rendering.read(folder / "expected.json")
        for row, val in zip(
            book.active.iter_rows(max_row=len(wanted), max_col=2, values_only=True),
            wanted,
            strict=True,
        ):
            need(
                row[1] is not None and abs(D(str(row[1])) - D(val)) < D("0.0000001"),
                "formula_mismatch",
            )
    finally:
        book.close()


def show(x, rate=False):
    if x is None:
        return "无可比值"
    return pct(x) if rate else f"{x:.2f}"


def describe(q, f, tables, checks):
    m = f["metrics"]
    title = {
        "pass": "质量检验分析",
        "ratio": "比率分析",
        "amount": "金额分析",
        "number": "数据分析",
    }[q.mode]
    title = q.value + "统计报告" if q.mode == "number" else title + "报告"
    metric = f["metric"]
    label = {
        "pass": "合格记为 1，不合格记为 0",
        "amount": "金额逐笔四舍五入至分",
        "ratio": f"合计除以 {q.denominator} 合计",
    }.get(q.mode, "非空数值")
    sections = [
        f"统计字段为{q.value}，{label}。有效样本 {m['样本数']} 条，合计 {m['合计']:.2f}，平均值 {m['平均值']:.2f}。"
    ]
    if f["rate"]:
        sections.append(metric + "为 " + pct(m[metric]) + "。")
    sections.append("，".join(k + " " + show(m[k]) for k in list(m)[3:8]) + "。")
    sections.extend(f["findings"])
    if f["groups"]:
        sections.append(f"按{q.group}比较（贡献按分子合计计算）")
        for k, v, n, part, pos in f["groups"]:
            sections.append(
                f"{k}　{n} 条，{metric} {show(v, f['rate'])}，贡献 {pct(part)}，排名 {pos or '不适用'}。"
            )
    if f["months"]:
        sections.append("月度变化（增长率按差额除以基期绝对值）")
        for k, v, mom, yoy in f["months"]:
            sections.append(
                f"{k}　{metric} {show(v, f['rate'])}，环比 {pct(mom)}，同比 {pct(yoy)}。"
            )
        mom = f["months"][-1][2]
        if mom is not None:
            sections.append(
                "末月较上月"
                + ("上升" if mom > 0 else "下降" if mom < 0 else "持平")
                + "。建议按同口径检查明细后再判断原因。"
            )
    if f["cross"]:
        sections.append(f"{q.group}与{q.cross}交叉汇总")
        sections.extend(f"{a} / {b}　{metric} {show(v, f['rate'])}" for a, b, v in f["cross"])
    sections.extend(["数据核对", f["quality"], *[x[0] for x in tables]])
    sections.append(
        "筛选条件为 " + str(q.where) if q.where else "包含选定范围内全部符合口径的记录。"
    )
    if q.join:
        sections.append(f"按{q.join}匹配最后一张表，要求右表键唯一且全部匹配。")
    if checks:
        sections.append(f"已对 {len(checks)} 项公式独立计算并与隔离重算结果核对，未采用源缓存。")
    return {"title": title, "paragraphs": sections}, metric


def workbook(folder, q, tables, rows, checks, f, title, metric):
    with xlsxwriter.Workbook(
        folder / "out.xlsx",
        {"strings_to_formulas": False, "strings_to_urls": False, "tmpdir": str(folder)},
    ) as b:
        main = b.add_worksheet("统计汇总")
        head = b.add_format(
            {
                "bg_color": "#17365D",
                "font_color": "white",
                "bold": True,
                "align": "center",
                "valign": "vcenter",
            }
        )
        big = b.add_format(
            {
                "font_size": 16,
                "text_wrap": True,
                "bold": True,
                "font_color": "#153865",
                "bottom": 1,
                "bottom_color": "#6D9FD3",
            }
        )
        num = b.add_format({"num_format": "#,##0.00"})
        percent = b.add_format({"num_format": "0.00%"})
        day = b.add_format({"num_format": "yyyy-mm-dd"})

        wrapped = b.add_format({"text_wrap": True, "valign": "vcenter"})

        def table(name, cols, data, pc=()):
            w = b.add_worksheet(name)
            w.set_landscape()
            w.fit_to_pages(1, 0)
            w.repeat_rows(0)
            w.freeze_panes(1, 1)
            for j, header in enumerate(cols):
                w.write_string(0, j, header, head)
            w.set_row(0, 24)
            w.set_default_row(19)
            w.autofilter(0, 0, len(data), len(cols) - 1)
            widths = []
            for j, col in enumerate(cols):
                width = max(
                    [len(str(col)) * 2]
                    + [len(str(r[j])) * 2 for r in data[:60] if isinstance(r[j], str)]
                )
                widths.append(min(82, max(width + 3, 18)))
                w.set_column(j, j, widths[-1])
            for i, row in enumerate(data, 1):
                lines = max(
                    (
                        sum(1 + len(v) * 2 // max(1, widths[j] - 2) for v in x.splitlines())
                        for j, x in enumerate(row)
                        if isinstance(x, str)
                    ),
                    default=1,
                )
                if lines > 1:
                    w.set_row(i, min(400, 19 * lines))
                for j, x in enumerate(row):
                    if (
                        isinstance(x, str)
                        and name == "处理明细"
                        and cols[j] == q.value
                        and q.mode != "pass"
                        and x
                    ):
                        from .sheets import number

                        w.write_number(i, j, float(number(x)), percent if x.endswith("%") else num)
                    elif (
                        isinstance(x, str)
                        and name == "处理明细"
                        and cols[j] == q.month
                        and len(x) == 10
                    ):
                        w.write_datetime(i, j, date.fromisoformat(x), day)
                    elif isinstance(x, str):
                        w.write_string(i, j, x, wrapped)
                    elif isinstance(x, date):
                        w.write_datetime(i, j, x, day)
                    elif isinstance(x, (D, float)):
                        w.write_number(i, j, float(x), percent if j in pc else num)
                    elif x is None and j in pc:
                        w.write_string(i, j, "无可比值")
                    else:
                        w.write(i, j, x)
            return w

        main.set_landscape()
        main.fit_to_pages(1, 1)
        main.hide_gridlines(2)
        main.set_default_row(18)
        main.set_column("A:A", 2)
        main.set_column("B:C", 23)
        main.set_column("D:D", 3)
        main.set_column("E:K", 10)
        main.merge_range("B2:J2", title, big)
        main.set_row(1, 30 * max(1, (len(title) + 31) // 32))
        main.write("B3", "统计汇总")
        main.write_row("B5", ["指标", "结果"], head)
        main.set_row(4, 23)
        table("计量依据", [q.value, q.denominator or "记录权重"], f["values"])
        end = len(f["values"]) + 1
        ref = f"'计量依据'!A2:A{end}"
        for i, (k, v) in enumerate(f["metrics"].items()):
            main.write(5 + i, 1, k)
            if i < 8:
                op = ["COUNT", "SUM", "AVERAGE", "MIN", "MAX", "MEDIAN", "VARP", "STDEVP"][i]
                formula = f"={op}({ref})" if i < 2 else f'=IF(C6=0,"无样本",{op}({ref}))'
            else:
                den = f"SUM('计量依据'!B2:B{end})"
                formula = f'=IF({den}=0,"无可比值",C7/{den})'
            main.write_formula(
                5 + i,
                2,
                formula,
                percent if i == 8 else num,
                float(v) if v is not None else "无可比值",
            )
        if f["findings"]:
            main.set_row(16, 34)
            main.merge_range(
                "B17:K17",
                "".join(f["findings"]),
                b.add_format({"text_wrap": True, "bold": True, "font_color": "#17365D"}),
            )
        main.merge_range("B19:K19", f["quality"])
        main.set_row(17, 28)
        main.merge_range(
            "B18:K18",
            {
                "pass": "合计为合格件数，合格率以有效检验件数为分母。",
                "amount": "金额逐笔四舍五入到分，贡献占比按各组合计除以总额计算。",
                "ratio": f"总比率以{q.denominator}合计为分母。",
                "number": f"统计列为{q.value}，仅计非空数值。",
            }[q.mode],
        )
        main.merge_range(
            "B20:K20",
            "汇总公式引用计量依据。分组、月度及报告按生成时的数据保留，更新源数据后请重新生成。",
        )
        main.merge_range(
            "B21:K21", "筛选条件　" + str(q.where) if q.where else "筛选范围　全部选定记录"
        )
        rates = [1] if f["rate"] else []
        if f["groups"]:
            table("分组", [q.group, metric, "样本数", "贡献占比", "排名"], f["groups"], rates + [3])
        if f["cross"]:
            table("交叉统计", [q.group, q.cross, metric], f["cross"], [2] if f["rate"] else [])
        if f["months"]:
            table("月度", ["月份", metric, "环比", "同比"], f["months"], rates + [2, 3])
        if f["months"] or f["groups"]:
            series = f["months"] or f["groups"]
            name = "月度" if f["months"] else "分组"
            labels = [name, 1, 0, len(series), 0]
            values = [name, 1, 1, len(series), 1]
        else:
            labels = ["统计汇总", 7, 1, 9, 1]
            values = ["统计汇总", 7, 2, 9, 2]
            metric = "均值与极值"
        chart = b.add_chart({"type": "column"})
        chart.add_series(
            {
                "name": metric,
                "categories": labels,
                "values": values,
                "line": {"color": "#0962AD"},
                "fill": {"color": "#0962AD"},
            }
        )
        chart.set_title({"name": metric})
        chart.set_legend({"none": True})
        chart.set_size({"width": 450, "height": 250})
        if f["rate"] and (f["groups"] or f["months"]):
            chart.set_y_axis({"num_format": "0%"})
        main.insert_chart("E5", chart)
        table("处理明细", list(rows[0]), [list(r.values()) for r in rows])
        for i, (desc, cols, records) in enumerate(tables, 1):
            table(f"来源{i}", cols, [[r[c] for c in cols] for r in records])
            main.write(21 + i, 1, f"来源{i}")
            main.merge_range(21 + i, 2, 21 + i, 10, "", b.add_format({"text_wrap": True}))
            main.set_row(21 + i, 33)
            main.write_string(21 + i, 2, desc, b.add_format({"text_wrap": True}))
        if checks:
            table(
                "公式核对",
                ["来源", "原公式（文本）", "原缓存", "独立计算与重算核对值"],
                [[ref, expression, cache, val] for _, _, val, ref, expression, cache in checks],
            )


def slides(folder, q, f, title, metric):
    from . import presentation

    m = f["metrics"]
    stats = dict(
        count=m["样本数"],
        column=q.value,
        range="非空样本",
        **{
            k: show(m[label])
            for k, label in zip(
                ("sum", "mean", "min", "max"), ("合计", "平均值", "最小值", "最大值"), strict=True
            )
        },
    )
    pages = []

    def page(kind, t, *pts):
        pages.append({"kind": kind, "title": t, "points": list(pts)})

    page("metric", "样本与合计", q.value + "，按有效记录统计")
    series = f["months"] or f["groups"]
    if series:
        need(
            len(series) <= 10 and all(len(r[0]) <= 10 and r[1] is not None for r in series),
            "sheet_chart_scope",
        )
        stats["series"] = [[r[0], show(r[1] * 100 if f["rate"] else r[1])] for r in series]
        stats["series_name"] = metric + ("（%）" if f["rate"] else "")
        page(
            "chart",
            ("月度" if f["months"] else "分组") + metric,
            stats["series_name"] + "，以实际纳入的记录为准",
        )
    else:
        page("chart", "最小值、平均值与最大值", q.value)
    page("table", "统计结果核对", q.value)
    for key, label in (("groups", "分组结果"), ("months", "月度结果")):
        for i in range(0, len(f[key]), 4):
            page(
                "point",
                label,
                *[r[0] + "　" + metric + " " + show(r[1], f["rate"]) for r in f[key][i : i + 4]],
            )
    page(
        "summary",
        "复核要点",
        metric + " " + show(m[metric], f["rate"]),
        *f["findings"][:2],
        "核对样本范围和重复记录，再解释差异。",
    )
    draft = {
        "stats": stats,
        "deck": {"title": title, "style": "商务", "audience": "业务复核", "pages": pages},
    }
    presentation.build(folder, draft)
    presentation.check(folder, draft, False)


def run(folder):
    spec = rendering.read(folder / "input.json")
    q = Query.model_validate(spec["sheet"])
    tables, rows, checks, f = compute(folder, spec["sources"], q)
    draft, metric = describe(q, f, tables, checks)
    if checks:
        audit(folder, checks)
        rendering.write(folder / "expected.json", [str(v[2]) for v in checks])
    rendering.write(folder / "draft.json", draft)
    for fmt in spec["formats"]:
        if fmt == "xlsx":
            workbook(folder, q, tables, rows, checks, f, draft["title"], metric)
            wb = load_workbook(folder / "out.xlsx", data_only=True)
            try:
                need(
                    wb.active["C6"].value == len(f["values"]) and wb.active._charts,
                    "quality_failed",
                )
                need(D(str(wb.active["C7"].value)) == f["metrics"]["合计"], "sheet_precision")
            finally:
                wb.close()
        elif fmt == "pptx":
            slides(folder, q, f, draft["title"], metric)
        else:
            from types import SimpleNamespace

            ctx = SimpleNamespace(stage=folder / "stage", params={"step": fmt})
            rendering.execute(ctx)
            rendering.verify(ctx)
    rendering.write(
        folder / "facts.json",
        json.loads(json.dumps({k: v for k, v in f.items() if k != "values"}, default=str)),
    )

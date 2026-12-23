"""Bounded tabular operations. Never evaluate source expressions or use their caches."""

import csv
import io
import re
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, localcontext
from decimal import Decimal as D
from statistics import median, pvariance
from typing import Annotated, Literal

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter
from pydantic import BaseModel, ConfigDict, Field

Name = Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[^\x00-\x1f]+$")]


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    value: Name
    group: Name | None = None
    cross: Name | None = None
    month: Name | None = None
    denominator: Name | None = None
    join: Name | None = None
    stack: bool = False
    sheets: list[Name] = Field(default_factory=list, max_length=12)
    header: int | None = Field(None, ge=1, le=20)
    start: int | None = Field(None, ge=2, le=20001)
    end: int | None = Field(None, ge=2, le=20001)
    where: dict[Name, Name] = Field(default_factory=dict, max_length=5)
    sort: Name | None = None
    descending: bool = False
    rename: dict[Name, Name] = Field(default_factory=dict, max_length=8)
    add: dict[Name, Name] = Field(default_factory=dict, max_length=8)
    drop: list[Name] = Field(default_factory=list, max_length=8)
    deduplicate: bool = False
    mode: Literal["amount", "number", "pass", "ratio"] = "number"


def need(test, code="sheet_scope"):
    if not test:
        raise ValueError(code)


def number(v):
    need(type(v) in (D, float, int, str), "sheet_type")
    t = str(v).strip().removeprefix("¥").removeprefix("￥")
    if "," in t:
        need(re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", t), "sheet_type")
        t = t.replace(",", "")
    need(re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)%?", t) or type(v) in (float, D), "sheet_type")
    x = D(t.rstrip("%")) / (100 if t.endswith("%") else 1)
    need(
        x.is_finite()
        and abs(x) < D("1e14")
        and x.as_tuple().exponent >= -12
        and len(x.normalize().as_tuple().digits) <= 15,
        "sheet_precision",
    )
    return x


def source(path, name, checks, sheets):
    if name.lower().endswith(".csv"):
        from app.gateway.extract import text_value

        yield "CSV", csv.reader(io.StringIO(text_value(path.read_bytes())), strict=True)
        return
    # Formula extraction and cached values are distinct passes. Only same-sheet
    # rectangular linear ranges of literal numbers enter the cross-check book.
    with path.open("rb") as a, path.open("rb") as b:
        wb = load_workbook(a, read_only=True, keep_links=False)
        cache = load_workbook(b, read_only=True, data_only=True, keep_links=False)
        try:
            need(1 <= len(wb.worksheets) <= 12)
            for ws in wb:
                if sheets and ws.title not in sheets:
                    continue
                other = cache[ws.title]
                for sheet in (ws, other):
                    sheet.reset_dimensions()
                rows = []
                pending = []
                used = 0
                for n, (r, cr) in enumerate(zip(ws.rows, other.rows, strict=True), 1):
                    used += len(r)
                    need(n <= 20001 and len(r) <= 64 and used <= 200000, "sheet_limit")
                    row = []
                    for i, (cell, cached) in enumerate(zip(r, cr, strict=True)):
                        need(cell.data_type != "e", "sheet_error_cell")
                        if cell.data_type == "f":
                            m = re.fullmatch(
                                r"=(SUM|AVERAGE|MIN|MAX)\(([A-Z]{1,2})([1-9]\d{0,4}):([A-Z]{1,2})([1-9]\d{0,4})\)",
                                str(cell.value),
                                re.IGNORECASE,
                            )
                            need(m and len(pending) < 100, "unsupported_formula")
                            pending.append((n - 1, i, m, cached.value, cell.coordinate))
                            row.append(None)
                        else:
                            row.append(cell.value)
                    rows.append(row)
                formulas = {(r, i) for r, i, *_ in pending}
                for r, i, m, cached, ref in pending:
                    j = column_index_from_string(m[2]) - 1
                    lo, hi = int(m[3]) - 1, int(m[5])
                    last = column_index_from_string(m[4])
                    need(j < last <= 64 and (last == j + 1 or hi == lo + 1), "unsupported_formula")
                    need(
                        0 <= lo < hi <= len(rows) and hi - lo <= 1000 and len(checks) < 100,
                        "unsupported_formula",
                    )
                    values = []
                    for k in range(lo, hi):
                        for col in range(j, last):
                            need(
                                (k, col) not in formulas
                                and col < len(rows[k])
                                and type(rows[k][col]) in (int, float),
                                "unsupported_formula",
                            )
                            values.append(number(rows[k][col]))
                    need(sum(len(x[1]) for x in checks) + len(values) <= 20000, "sheet_limit")
                    op = m[1].upper()
                    val = {
                        "SUM": sum(values),
                        "AVERAGE": sum(values) / len(values),
                        "MIN": min(values),
                        "MAX": max(values),
                    }[op]
                    checks.append(
                        (
                            op,
                            values,
                            val,
                            f"{name} / {ws.title} / {ref}",
                            m[0],
                            str(cached) if cached is not None else "缺失",
                        )
                    )
                    rows[r][i] = val.quantize(D("1e-12")).normalize()
                yield ws.title, rows
        finally:
            wb.close()
            cache.close()


def read_tables(folder, sources, q):
    found = set()
    tables = []
    checks = []
    budget = 0
    for i, item in enumerate(sources):
        included = False
        for sheet, reader in source(folder / f"s{i}", item["name"], checks, q.sheets):
            if q.sheets and sheet not in q.sheets:
                continue
            included = True
            found.add(sheet)
            rows = []
            for row in reader:
                row = [None if v == "" else v for v in row]
                budget += len(row)
                need(
                    budget <= 200000
                    and len(row) <= 64
                    and len(rows) < 20001
                    and all(len(str(v)) <= 512 for v in row),
                    "sheet_limit",
                )
                rows.append(row)
            h = q.header or next(
                (n for n, r in enumerate(rows[:20], 1) if any(v is not None for v in r)), 0
            )
            if (
                not q.header
                and h
                and h < len(rows)
                and len(rows[h - 1]) == 1
                and len(rows[h]) > 1
                and all(isinstance(c, str) for c in rows[h])
            ):
                h += 1
            need(1 <= h < len(rows) and len(tables) < 12)
            cols = [str(v).strip() if v is not None else "" for v in rows[h - 1]]
            need(
                cols and len(set(cols)) == len(cols) and all(c and len(c) <= 40 for c in cols),
                "sheet_header",
            )
            first, last = q.start or h + 1, q.end or len(rows)
            need(h < first <= last <= len(rows))
            data = []
            for row in rows[first - 1 : last]:
                need(len(row) <= len(cols), "sheet_header")
                data.append(dict(zip(cols, row + [None] * (len(cols) - len(row)), strict=True)))
            tables.append(
                (
                    f"{item['name']} / {sheet} / A{h}:{get_column_letter(len(cols))}{last}（数据始于第{first}行）",
                    cols,
                    data,
                )
            )
        need(included)
    need(not set(q.sheets) - found)
    return tables, checks


def prepare(tables, q):
    _, cols, rows = tables[0]
    rows = [r.copy() for r in rows]
    key = q.join
    for k, (_, names, data) in enumerate(tables[1:], 1):
        if key and k == len(tables) - 1:
            need(set(cols) & set(names) == {key}, "sheet_join")
            lookup = {r[key]: r for r in data}
            need(
                None not in lookup
                and len(lookup) == len(data)
                and all(r[key] in lookup for r in rows),
                "sheet_join",
            )
            rows = [r | lookup[r[key]] for r in rows]
            cols = cols + [x for x in names if x != key]
        else:
            need(q.stack and names == cols, "sheet_merge")
            rows.extend(r.copy() for r in data)
    need(not key or len(tables) > 1, "sheet_join")
    need(
        set(q.where) | set(q.drop) | set(q.rename) <= set(cols) and not set(q.drop) & set(q.rename)
    )
    new = [q.rename.get(c, c) for c in cols if c not in q.drop] + list(q.add)
    need(
        len(new) == len(set(new)) and len(rows) * len(new) <= 200000 and len(rows) <= 20000,
        "sheet_limit",
    )
    need(all(c in new for c in (q.value, q.sort, q.month, q.group, q.cross, q.denominator) if c))
    out = []
    seen = set()
    dup = 0
    for r in rows:
        if any(r[c] is None or str(r[c]) != v for c, v in q.where.items()):
            continue
        sig = tuple(r.values())
        if sig in seen:
            dup += 1
            if q.deduplicate:
                continue
        seen.add(sig)
        out.append({q.rename.get(c, c): r[c] for c in cols if c not in q.drop} | q.add)
    need(out, "sheet_empty")
    if q.sort:

        def order(r):
            v = r[q.sort]
            try:
                return (0, number(v))
            except ValueError:
                return (1, str(v))

        out.sort(key=order, reverse=q.descending)
    return out, dup


def pct(v):
    return "无可比值" if v is None else f"{v:.2%}"


def compare(periods, month, step):
    old = periods.get(month - step)
    if old is None or old == 0 or periods[month] is None:
        return None
    return (periods[month] - old) / abs(old)


def analyse(rows, q, dup):
    need((q.mode == "ratio") == bool(q.denominator))
    valid = []
    groups = defaultdict(list)
    periods = defaultdict(list)
    cross = defaultdict(list)
    missing = 0
    for row in rows:
        v = row[q.value]
        if v is None or (q.denominator and row[q.denominator] is None):
            missing += 1
            continue
        if q.mode == "pass":
            need(v in ("合格", "不合格"), "sheet_type")
            x = D(int(v == "合格"))
        else:
            x = number(v)
            if q.mode == "amount":
                x = x.quantize(D(".01"), rounding=ROUND_HALF_UP)
        y = number(row[q.denominator]) if q.denominator else D(1)
        need(y >= 0 and (not q.denominator or y > 0 or x == 0), "sheet_denominator")
        pair = (x, y)
        valid.append(pair)
        if q.group:
            g = str(row[q.group]) if row[q.group] is not None else "未填写"
            groups[g].append(pair)
            if q.cross:
                cross[g, str(row[q.cross])].append(pair)
        if q.month:
            t = str(row[q.month])
            need(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])(-\d\d( 00:00:00)?)?", t), "sheet_date")
            d = date.fromisoformat(t[:10] if len(t) > 7 else t + "-01")
            periods[d.year * 12 + d.month - 1].append(pair)
    need(valid, "sheet_empty")
    need(
        len(groups) <= 60
        and len(periods) <= 120
        and len(cross) <= 200
        and (not q.cross or q.group),
        "sheet_limit",
    )
    rate = q.mode in ("pass", "ratio")

    def measure(items):
        a, b = map(sum, zip(*items, strict=True))
        return (a / b if b else None) if rate else a

    nums = [x for x, _ in valid]
    n = len(nums)
    total = sum(nums)
    need(abs(total) < D("1e14"), "sheet_precision")
    variance = pvariance(nums)
    sd = variance.sqrt()
    unusual = sum(abs(x - total / n) > 3 * sd for x in nums)
    metrics = {
        "样本数": n,
        "合计": total,
        "平均值": total / n,
        "最小值": min(nums),
        "最大值": max(nums),
        "中位数": median(nums),
        "总体方差": variance,
        "总体标准差": sd,
    }
    if rate:
        metrics["合格率" if q.mode == "pass" else "比率"] = measure(valid)
    bymonth = {k: measure(periods[k]) for k in sorted(periods)}
    months = [
        [f"{k // 12:04}-{k % 12 + 1:02}", v, compare(bymonth, k, 1), compare(bymonth, k, 12)]
        for k, v in bymonth.items()
    ]
    grouped = sorted(
        [
            [k, measure(v), len(v), sum(x for x, _ in v) / total if total else None]
            for k, v in groups.items()
        ],
        key=lambda r: (r[1] is not None, r[1] or 0),
        reverse=True,
    )
    position = None
    prior = None
    for rank, r in enumerate(grouped, 1):
        if prior != r[1]:
            position = rank
        prior = r[1]
        r.append(position if prior is not None else None)
    quality = f"缺失指标排除 {missing} 行，重复行 {dup} 行（{'已去重' if q.deduplicate else '保留'}），偏离均值超过三个总体标准差 {unusual} 行。"
    return {
        "metrics": metrics,
        "months": months,
        "groups": grouped,
        "cross": [[a, b, measure(v)] for (a, b), v in cross.items()],
        "quality": quality,
        "rate": rate,
        "values": valid,
    }


def compute(folder, sources, q):
    with localcontext() as ctx:
        ctx.prec = 40
        tables, checks = read_tables(folder, sources, q)
        rows, dups = prepare(tables, q)
        facts = analyse(rows, q, dups)
        facts["sources"] = [t[0] for t in tables]
        facts["scope"] = q.model_dump(exclude_defaults=True)
        facts["metric"] = "合格率" if q.mode == "pass" else "比率" if q.mode == "ratio" else "合计"
        facts["chart"] = [[r[0], r[1]] for r in (facts["months"] or facts["groups"])] or [
            [k, facts["metrics"][k]] for k in ("最小值", "平均值", "最大值")
        ]
        findings = []
        if facts["months"]:
            key, val, change, _year = facts["months"][-1]
            if val is not None:
                findings.append(
                    f"{key} 的{facts['metric']}为 "
                    + (f"{val:.2%}" if facts["rate"] else f"{val:.2f}")
                    + "。"
                )
            if change is not None:
                findings.append(
                    "较上月"
                    + (
                        f"增长 {change:.2%}"
                        if change > 0
                        else f"下降 {-change:.2%}"
                        if change < 0
                        else "持平"
                    )
                    + "。"
                )
        if facts["groups"]:
            key, val, n, _part, _ = facts["groups"][0]
            if val is not None and len(key) <= 10 and len(facts["groups"]) > 1:
                tie = "并列" if val == facts["groups"][1][1] else ""
                findings.append(f"{key}的{facts['metric']}{tie}最高，共 {n} 条有效记录。")
        facts["findings"] = findings
        return tables, rows, checks, facts

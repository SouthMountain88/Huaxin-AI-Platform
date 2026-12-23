"""Sequential execution, one terminal transaction even for Word + PDF."""

import asyncio
import hashlib
import json
import shutil
import time
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.control.shared import now
from app.db.models import OfficeFile as File
from app.gateway.history import own
from app.gateway.protocol import Reject, require

from . import planner, rendering, storage, tools
from .capacity import OUTPUT_BYTES
from .delivery import filename, title_for


def begin(engine, e, folder):
    from .service import authorized, find_file, find_job

    with Session(engine) as db, db.begin():
        job = find_job(db, e.uid, e.id, True)
        authorized(db, (e.uid, job.session_id))
        require(job.status == "queued" and not e.stop.is_set(), "cancelled", 409)
        job.status = "running"
        job.progress = 4
        job.started_at = now()
        job.params = job.params | {"timeline": ["读取附件" if e.live.sources else "准备任务"]}
        params = job.params.copy()
    total = 0
    for i, item in enumerate(e.live.sources):
        require(not e.stop.is_set(), "cancelled", 409)
        if "blocks" in item:
            continue
        with Session(engine) as db:
            obj = find_file(db, e.uid, UUID(item["id"]), e.cid)
            total += obj.stored_bytes
            require(total <= 100 << 20, "file_size", 413)
            require(obj.checksum == item["sha"], "source_changed", 409)
            shutil.copyfile(storage.check(obj), folder / f"s{i}")
    rendering.write(
        folder / "input.json",
        {
            "sources": e.live.sources,
            "intent": params["intent"],
            "text": e.live.text,
            "sheet": e.live.sheet,
            "speech": params.get("speech", False),
            "formats": params["formats"],
        },
    )
    return params


def mark(engine, e, n, receipts=None, phase=None):
    from .service import authorized, find_job

    with Session(engine) as db, db.begin():
        job = find_job(db, e.uid, e.id, True)
        authorized(db, (e.uid, job.session_id))
        require(job.status == "running" and not e.stop.is_set(), "cancelled", 409)
        if n is not None:
            job.progress = n
        if phase:
            phases = job.params.get("timeline", [])
            if not phases or phases[-1] != phase:
                job.params = job.params | {"timeline": [*phases, phase]}
        if receipts is not None:
            job.params = job.params | {"receipts": receipts}


def publish(engine, e, folder, params, deadline):
    from .service import authorized, find_job, parent, terminal

    title = title_for(folder, params)
    values = []
    for fmt in params["formats"]:
        path = folder / ("out." + fmt)
        require(
            path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= OUTPUT_BYTES,
            "quality_failed",
            422,
        )
        with path.open("rb") as f:
            values.append(
                (fmt, path, path.stat().st_size, hashlib.file_digest(f, "sha256").hexdigest())
            )
    added = []
    try:
        with Session(engine) as db, db.begin():
            own(db, e.uid, e.cid, True)
            job = find_job(db, e.uid, e.id, True)
            authorized(db, (e.uid, job.session_id))
            require(job.status == "running", "inactive_job", 409)
            prev = parent(db, e.uid, e.cid, params)
            for slot, (fmt, path, size, sha) in enumerate(values):
                require(not e.stop.is_set(), "cancelled", 409)
                base = prev if prev and prev.name.lower().endswith("." + fmt) else None
                fid = uuid4()
                version = base.version + 1 if base else 1
                series = base.series_id if base else fid
                name = filename(
                    title + (" 逐页参考讲稿" if params.get("speech") and fmt == "docx" else ""),
                    fmt,
                    version,
                )
                db.add(
                    File(
                        id=fid,
                        kind="result",
                        slot=slot,
                        job_id=e.id,
                        parent_id=base.id if base else None,
                        series_id=series,
                        version=version,
                        name=name,
                        stored_bytes=size,
                        checksum=sha,
                    )
                )
                db.flush()
                storage.publish(path, "result", fid)
                added.append(fid)
            require(not e.stop.is_set(), "cancelled", 409)
            require(time.monotonic() < deadline, "task_timeout", 408)
            if "steps" in params:
                receipts = job.params.get("receipts", []) + [
                    {
                        "step": "sheet." + fmt
                        if e.live.sheet
                        else {
                            "xlsx": "sheet.report",
                            "pptx": "slides.write",
                            "docx": "word.write",
                            "pdf": "slides.pdf" if "pptx" in params["formats"] else "pdf.write",
                        }[fmt],
                        "sha256": sha,
                    }
                    for fmt, _path, _size, sha in values
                ]
                require([r["step"] for r in receipts] == params["steps"], "incomplete_plan", 422)
                job.params = job.params | {"receipts": receipts}
            terminal(job, "succeeded")
    except BaseException:
        with Session(engine) as db:
            storage.cleanup([("result", fid) for fid in added if db.get(File, fid) is None])
        raise


def statistics(data):
    return [
        f"S{i} · {row['column']} · {row['range']}（非空数值，平均值四舍六入五成双，保留两位）\n"
        f"样本数 {row['count']}，合计 {row['sum']}，平均 {row['mean']}，最小 {row['min']}，最大 {row['max']}"
        for i, row in enumerate(data, 1)
    ]


async def execute(engine, e, limits):
    deadline = time.monotonic() + limits.seconds
    stage = storage.path("tmp", e.stage)
    folder = stage.parent
    params = await asyncio.to_thread(begin, engine, e, folder)
    receipts = []

    def record(step, result):

        digest = hashlib.sha256(
            json.dumps(result, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        receipts.append({"step": step, "sha256": digest})

    def remaining():
        require(not e.stop.is_set(), "cancelled", 409)
        left = deadline - time.monotonic()
        require(left > 0, "task_timeout", 408)
        return left

    async def phase(label):
        remaining()
        await asyncio.to_thread(mark, engine, e, None, phase=label)

    async def deliver():
        await phase("校验并保存文件")
        await asyncio.to_thread(publish, engine, e, folder, params, deadline)

    async def step(tool_name, percent):
        require(
            tool_name in tools.REGISTRY
            and (tool_name in params["steps"] or (e.live.sheet and tool_name == "sheet.check")),
            "invalid_plan",
            422,
        )
        label = {
            "source.read": "提取材料内容",
            "sheet.compute": "统计表格数据",
            "sheet.report": "整理数据、计算指标并生成报告",
            "sheet.check": "核对公式结果",
            "slides.write": "生成并检查幻灯片",
            "slides.pdf": "渲染并检查 PDF",
            "word.write": "生成并检查 Word",
            "pdf.write": "生成并检查 PDF",
        }[tool_name]
        await asyncio.to_thread(mark, engine, e, percent, phase=label)
        if tool_name == "slides.pdf":
            from .conversion import export

            await asyncio.to_thread(
                export, folder, e.stop, min(35, remaining()), limits.memory_mb << 20
            )
            remaining()
        action = rendering.ACTIONS[tool_name]
        work = tools.Work(
            tool_name,
            tools.Context(stage, {"step": action}, None),
            e.stop,
            min(35, remaining()),
            limits.memory_mb << 20,
            lambda _: None,
        )
        await asyncio.to_thread(tools.run, work)
        remaining()

    if e.live.sheet:
        from .conversion import export

        await step("sheet.report", 15)
        if (folder / "problem.json").exists():
            raise Reject(422, rendering.read(folder / "problem.json"))
        if (folder / "audit.xlsx").exists():
            await phase("重算工作簿公式")
            await asyncio.to_thread(
                export, folder, e.stop, min(35, remaining()), limits.memory_mb << 20, calc=True
            )
            await step("sheet.check", 70)
        record("source.read", [s["sha"] for s in params["inputs"]])
        record("sheet.report", rendering.read(folder / "facts.json"))
        await asyncio.to_thread(mark, engine, e, 90, receipts)
        remaining()
        await deliver()
        return

    data = []
    if params["inputs"]:
        await step("sheet.compute" if params["intent"] == "compute" else "source.read", 12)
        material = await asyncio.to_thread(rendering.read, folder / "material.json")
        if "error" in material:
            raise Reject(422, material["error"])
        data = material["data"]
        record("source.read", [(s["sha"], s["kind"]) for s in params["inputs"]])
        if params["intent"] == "compute":
            record("sheet.compute", data)
        await asyncio.to_thread(mark, engine, e, 30, receipts)
    replacement = None
    section = None
    if data and params["intent"] == "edit" and "pptx" not in params["formats"]:
        from .reduction import chapter, replace_section

        replacement = replace_section(data[0], e.live.text)
        if replacement is None:
            section = chapter(data[0], e.live.text)
            if section:
                data = [section[1]]
            require(len(data[0]) <= 5400, "scope_required", 422)
    reduced = params["intent"] == "rebuild" and sum(map(len, data)) > 5400
    if reduced:
        from .reduction import reduce_sources

        async def covered(n, total, span):
            receipts[0].setdefault("coverage", []).append(span)
            await asyncio.to_thread(mark, engine, e, 30 + int(20 * n / total), receipts)

        async def batch(n, total):
            await phase(f"处理长材料 · 第 {n}/{total} 批")

        data = await reduce_sources(
            e, data, asyncio.get_running_loop().time() + remaining(), covered, batch
        )
        remaining()
    if "pptx" in params["formats"]:
        from . import slides

        if params["intent"] == "edit":
            draft = {"edit": slides.edit_spec(e.live.text)}
        else:
            await phase("合并分段并规划幻灯片" if reduced else "规划幻灯片内容")
            content = await planner.infer(
                e,
                slides.prompt(params, e.live, data),
                asyncio.get_running_loop().time() + remaining(),
            )
            remaining()
            draft = slides.checked(content, params, data, e.live.text)
            if params["intent"] == "compute":
                draft = slides.metric_story(draft)
            from .layout import fits

            if not fits(draft["deck"]):
                # One bounded editorial pass, never retry an invalid plan or an upstream failure.
                require(
                    params["intent"] != "compute"
                    and sum(len(r.get("coverage", [])) for r in receipts) < 7,
                    "invalid_slide_plan",
                    422,
                )
                await phase("精简超出版面的内容")
                original = draft["deck"]
                body = slides.prompt(
                    params | {"slide_total": 1 + len(original["pages"])}, e.live, data
                )
                body["messages"][0]["content"] += (
                    "仅精简原稿以适配版面。保持页序、布局、受众、风格、来源、讲稿、每页要点数及关键事实。每页标题建议20字内，每个要点建议25字以内。"
                )
                body["messages"].append(
                    {"role": "user", "content": json.dumps(original, ensure_ascii=False)}
                )
                content = await planner.infer(
                    e, body, asyncio.get_running_loop().time() + remaining()
                )
                remaining()
                draft = slides.checked(content, params, data, e.live.text)
                new = draft["deck"]
                require(
                    fits(new)
                    and new["style"] == original["style"]
                    and new["audience"] == original["audience"]
                    and len(new["pages"]) == len(original["pages"])
                    and all(
                        x["kind"] == y["kind"]
                        and x["sources"] == y["sources"]
                        and len(x["points"]) == len(y["points"])
                        and x["notes"] == y["notes"]
                        for x, y in zip(original["pages"], new["pages"], strict=True)
                    ),
                    "invalid_slide_plan",
                    422,
                )
            record("report.build", draft)
            await asyncio.to_thread(mark, engine, e, 55, receipts)
        await asyncio.to_thread(rendering.write, folder / "draft.json", draft)
        await step("slides.write", 60)
        if params.get("speech"):
            await step("word.write", 80)
        if "pdf" in params["formats"]:
            await step("slides.pdf", 82)
        await deliver()
        return
    if params.get("speech"):
        await step("word.write", 60)
        await deliver()
        return
    if params.get("answer_id") and params["intent"] == "convert":
        lines = e.live.sources[0]["blocks"][0][1].splitlines()
        draft = {"title": "对话回答", "paragraphs": lines, "answer": True}
        await asyncio.to_thread(rendering.write, folder / "draft.json", draft)
        for fmt in params["formats"]:
            await step({"docx": "word.write", "pdf": "pdf.write", "xlsx": "sheet.report"}[fmt], 70)
        await deliver()
        return
    if replacement is not None:
        draft = {"title": "文档修订版", "paragraphs": replacement.splitlines()}
    elif "report.build" in params["steps"]:
        label = {"edit": "修订文稿", "compute": "分析统计结果"}.get(
            params["intent"], "规划文稿内容"
        )
        await asyncio.to_thread(mark, engine, e, 51, phase="整合分段内容" if reduced else label)
        content = await planner.infer(
            e,
            planner.payload(params, e.live, data),
            asyncio.get_running_loop().time() + remaining(),
        )
        remaining()
        plan = planner.accept(content, params)
        draft = {"title": plan.title, "paragraphs": plan.paragraphs}
        if section:
            heading = section[1].splitlines()[0]
            revised = (
                plan.paragraphs
                if plan.paragraphs[0].startswith(heading)
                else [heading, *plan.paragraphs]
            )
            draft["paragraphs"] = section[0].splitlines() + revised + section[2].splitlines()
        if params["intent"] == "compute":
            # Legacy model selects metric IDs. Never publish model guesses as findings.
            focus = plan.paragraphs[0].split("。", 1)[0]
            from decimal import Decimal

            spread = Decimal(data[0]["max"]) != Decimal(data[0]["min"])
            draft = {
                "title": data[0]["column"] + "统计分析",
                "paragraphs": [
                    focus + "。",
                    f"样本有一定离散度，最大值与最小值相差 {Decimal(data[0]['max']) - Decimal(data[0]['min'])}，建议复核极值记录。"
                    if spread
                    else "所选样本的数值相同。",
                ],
            }
    elif params["intent"] == "convert":
        draft = {"title": "文档文本重排", "paragraphs": data}
    else:
        draft = {"title": "数据统计报告", "paragraphs": []}
    if params["intent"] == "compute":
        draft["paragraphs"] = statistics(data) + draft["paragraphs"]
    if "report.build" in params["steps"]:
        record("report.build", draft)
        await asyncio.to_thread(mark, engine, e, 55, receipts)
    if data and material.get("evidence"):
        evidence = material["evidence"]
        if params["intent"] == "convert" and params["formats"] == ["docx"]:
            deck = params["inputs"][0]["name"].lower().endswith(".pptx")
            draft = {
                "title": "PPT 文字转写" if deck else "PDF 文字转写",
                "transcription": True,
                "paragraphs": [
                    "按幻灯片逐页转写提取到的文字，图表及图片请核对原件。"
                    if deck
                    else "逐页列出可编辑文本，最多十二页时附原页缩略图。表格、图形及识别内容请与原件核对。"
                ],
            }
        if "docx" in params["formats"]:
            draft["evidence"] = evidence
        if "pdf" in params["formats"]:
            draft["references"] = [row[0] for row in evidence]
    await asyncio.to_thread(rendering.write, folder / "draft.json", draft)
    for i, fmt in enumerate(params["formats"]):
        await step({"docx": "word.write", "pdf": "pdf.write"}[fmt], 60 + 20 * i)
    await deliver()

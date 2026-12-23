"""Intent routing and immutable bindings. Only the user's instruction selects capabilities."""

import hashlib
import json
import re
from dataclasses import dataclass, field
from uuid import UUID

from pydantic import BaseModel, Field, StrictStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ConversationAttachment as Attachment
from app.db.models import OfficeFile as File
from app.db.models import OfficeJob as Job
from app.gateway.history import load_file, own
from app.gateway.protocol import Reject, require

from . import followup as fu
from . import storage
from .capacity import OUTPUT_BYTES
from .sheets import Query


def sheet_instruction(text):
    """Only explicit, bounded column operations. Ambiguous clauses require clarification."""
    head = re.split("生成|制作|输出|导出", text, maxsplit=1)[0]
    col = re.search(r"(?:统计|计算)\s*([\w（）()]{1,40}?)列", head)
    if not col:
        return None
    args = {
        "value": col[1],
        "mode": "pass" if "合格率" in head else "amount" if "金额" in col[1] else "number",
    }
    if re.search("按月|同比|环比|月度", head):
        args["month"] = "日期"
    if "同表头追加" in head or "同表头合并" in head:
        args["stack"] = True
    if "去重" in head:
        args["deduplicate"] = True
    rest = head.replace(col[0], "").replace("同表头追加", "").replace("同表头合并", "")

    def clause(match):
        op = match[1]
        if op.startswith("按"):
            if op.endswith("分组"):
                args["group"] = match[2]
            elif op.endswith("关联"):
                args["join"] = match[2]
            elif op.endswith("交叉"):
                args["cross"] = match[2]
            else:
                args["sort"] = match[2]
                args["descending"] = "降序" in op
        elif op.startswith("第"):
            args.update(start=int(match[3]), end=int(match[4]))
        elif op.startswith("筛选"):
            args.setdefault("where", {})[match[5]] = match[6]
        elif op.startswith("删除"):
            args.setdefault("drop", []).append(match[7])
        elif op.startswith("新增"):
            args.setdefault("add", {})[match[8]] = match[9]
        elif op.startswith("重命名"):
            args.setdefault("rename", {})[match[10]] = match[11]
        elif op.startswith("工作表"):
            args.setdefault("sheets", []).append(match[12])
        return ""

    rest = re.sub(
        r"(按([\w（）()]{1,40}?)(?:分组|关联|交叉|升序|降序)|第(\d{1,5})[至到-](\d{1,5})行|筛选(\w{1,40})[=＝]([\w.-]{1,40})|删除(\w{1,40}?)列|新增(\w{1,40})[=＝]([\w.-]{1,40})|重命名(\w{1,40}?)为(\w{1,40})|工作表[《“]([^》”]{1,40})[》”])",
        clause,
        rest,
    )
    if re.search(
        "不去重|不要|交叉|关联|合并|筛选|排序|排名前|第.+行|工作表|删除|重命名|新增|占比率|区间|仅|排除|前.+条|范围|季度|升序|降序|分组|指定|大于|小于|其中|除外|只取",
        rest,
    ):
        return None
    return Query.model_validate(args)


def report(spec, sources, request_hash, app, headers):
    text = spec.text
    if not sources or any(
        s["kind"] not in ("original", "result") or not s["name"].lower().endswith((".xlsx", ".csv"))
        for s in sources
    ):
        return clarify("请选择本会话中保留的 XLSX 或 CSV 原件。")
    target = re.split("生成|制作|输出|导出", text.lower())[-1]
    out = [
        fmt
        for fmt, pattern in (
            ("xlsx", "excel|xlsx"),
            ("docx", "word|docx"),
            ("pptx", "ppt|演示稿"),
            ("pdf", "pdf"),
        )
        if re.search(pattern, target)
    ]
    if not out:
        return clarify("请指定 Excel、Word、PPT 或 PDF 输出。")
    q = spec.sheet
    if q is None:
        q = sheet_instruction(text)
        if q is None:
            return clarify(
                "请明确统计列和条件，例如“统计金额列，按部门分组，生成 Excel 和 Word”。联合材料请写明“同表头追加”或“按工号关联”。"
            )
    if (
        (q.cross and not q.group)
        or (bool(q.denominator) != (q.mode == "ratio"))
        or (q.join and len(sources) < 2)
    ):
        return clarify("请确认交叉统计的分组、比例分母和关联来源。")
    if len(sources) > 1 and not (q.stack or q.join):
        return clarify("请选择同表头追加，或指定右表唯一关联键。")
    return {
        "fingerprint": request_hash,
        "intent": "compute",
        "response_kind": "none",
        "inputs": sources,
        "steps": ["source.read", "sheet.report", *["sheet." + fmt for fmt in out]],
        "formats": out,
        "previous_id": None,
        "reserve": len(out) * OUTPUT_BYTES,
    }, Live(text, sources, app, headers, q.model_dump())


class Intent(BaseModel, extra="forbid"):
    conversation_id: UUID
    submission_id: UUID
    message_id: UUID | None = None
    workspace: bool = False
    sheet: Query | None = None
    text: StrictStr = Field(min_length=1, max_length=1600, pattern=r"^[^\x00]+$")
    inputs: list[StrictStr] = Field(default_factory=list, max_length=5)


@dataclass
class Live:
    text: str = field(repr=False)
    sources: list = field(repr=False)
    app: object = field(repr=False)
    headers: list = field(repr=False)
    sheet: dict | None = field(default=None, repr=False)


def clarify(reason):
    return {"route": "clarify", "question": reason}


def normalize(text):
    return re.sub("演示文稿|幻灯片|课件", "演示稿", text.strip().lower())


def route(text, selected=False):
    t = normalize(text)
    if not t:
        return "clarify"
    if re.search(
        r"不要|不需要|无需|别(?:给|做|生成|制作)|不必|不用|不想|暂不|只问|仅解释", t
    ) and not re.search("无需分析|无需模型", t):
        return "analysis" if selected else "chat"
    if fu.consultation(t):
        return "analysis" if selected else "chat"
    if fu.SHORTEN.search(t) and re.search("ppt|演示稿", t):
        return "rebuild"
    if fu.SPEECH.search(t) and re.search("给|配|生成|写|提供|制作|来|做", t) and "什么" not in t:
        return "generate"
    if "保留" in t and re.search("增加|加入|添加|补充", t):
        return "edit"
    if re.search(
        r"^(?:请问|解释|什么是|如何|怎样|怎么|能否介绍)|是什么|什么意思|(?:不要|不用|禁止)(?:生成|创建|制作|修改|转换|导出|输出)|有什么区别|支持.*吗[？?]?$",
        t,
    ):
        return "analysis" if selected else "chat"
    edit = bool(
        re.search(
            "移到第|移动到第|调到第|(?<!可)编辑|替换|改为|改成|修改|修订|更新|再改|改写|补充|润色|增加一|追加",
            t,
        )
    )
    creation = bool(
        re.search("生成|写一|写份|撰写|制作|做一|做份|创建|新建|输出|导出|编写|起草|做成", t)
    )
    document = bool(re.search(r"word|docx|pdf|ppt|xlsx|报告|文档|文件|手册|简报|报表|演示稿", t))
    if selected and creation and re.search("合格率|分组|方差|同比|环比|中位数|排名|标准差", t):
        return "compute"
    if re.search("统计|汇总|合计|求和|计算|平均值", t) and re.search(
        r"表格|excel|xlsx|列(?!举|出|入|为|表)|金额|数据", t
    ):
        return "compute"
    if (
        re.search(r"转(?:换)?(?:为|成|到|一下)?\s*(?:word|pdf|docx|ppt|xlsx|演示稿)|格式转换", t)
        and not edit
    ):
        return "convert"
    if fu.table_export(t) and not edit:
        return "rebuild"
    if edit and (document or selected or re.search("上[次一]|刚才|这份|那份", t)):
        return "edit"
    if re.search("重构|整理[成为]|改编|提取.*(?:生成|编写)|编成", t) and document:
        return "rebuild"
    if (
        fu.DELIVERY.search(t)
        and not edit
        and not re.search("为什么|怎么|如何|能否|教程|是什么|格式区别|打不开", t)
    ):
        return "rebuild" if fu.REFERENCE.search(t) else "generate"
    if creation and document:
        return "generate"
    if re.search("帮我处理|处理一下|改一下|转换一下", t):
        return "clarify"
    if selected or re.search("图片|截图|附件|这份|这张|总结|分析|主要讲|上一份", t):
        return "analysis"
    return "chat"


def requested_version(text):
    version = re.search(r"第\s*(\d{1,5})\s*版|(?<![a-zA-Z0-9])[vV](\d{1,5})(?!\d)", text)
    return int(version[1] or version[2]) if version else None


def formats(text, kind):
    t = normalize(text)
    if fu.SPEECH.search(t):
        if (
            re.search("生成|制作|做一|输出", t)
            and re.search("ppt|演示稿", t)
            and not re.search("上一份|上份|这份ppt|对应上", t)
        ):
            return ["pptx", "docx"]
        return ["docx"]
    if kind in ("generate", "rebuild", "compute"):
        # Names and extensions before the requested operation describe sources.
        target = re.split(r"生成|导出|输出|做成|制作|编写|撰写|创建", t, maxsplit=1)
        if len(target) == 2 and re.search(
            r"word|docx|pdf|ppt|xlsx|excel|报告|手册|简报|文档", target[1]
        ):
            t = target[1]
    if kind == "rebuild" and re.search("整理成|整理为|改编成|重构成", t):
        t = re.split("整理成|整理为|改编成|重构成", t)[-1]
    if kind == "convert":
        t = re.split(r"转(?:换)?(?:为|成|到|一下)?", t)[-1]
    if re.search(r"pptx?|演示稿|幻灯片", t) and not re.search(r"word|docx|xlsx|excel", t):
        return ["pptx", "pdf"] if "pdf" in t else ["pptx"]
    if re.search(r"(?:^|输出|生成|制作|成|为|和|、)\s*(?:一份)?\s*(pptx?|xlsx|excel|演示稿)", t):
        return []
    out = []
    if re.search(r"word|docx", t):
        out.append("docx")
    if "pdf" in t:
        out.append("pdf")
    if (
        not out
        and kind != "convert"
        and (kind in {"edit", "compute"} or re.search("简报|报告|手册|文档", t))
    ):
        out = ["docx"]
    return out


FILE_SUFFIX = re.compile(
    r"\.(?:docx|pdf|pptx|xlsx|txt|md|csv|json|png|jpe?g|webp)(?![a-z0-9])", re.IGNORECASE
)


def named_source(text, name):
    # Chinese instruction words may be adjacent to a filename, but not another filename prefix.
    return re.search(
        r"(?<![a-zA-Z0-9_.-])" + re.escape(name) + r"(?![a-zA-Z0-9_.-])", text, re.IGNORECASE
    )


def needs_source(text):
    if re.search("联合|合并|对比|根据这|多份", text):
        return True
    prefix = re.split("生成|制作|输出|导出|撰写|编写|写一|创建", text.lower())[0]
    return bool(
        re.search(
            r"(?:根据|基于|参照|参考).{0,16}(?:附件|文件|材料|原件|原稿|word|pdf|ppt|excel)", prefix
        )
        or re.search(r"用.{0,8}(?:附件|文件|材料|原件|原稿)", prefix)
    )


def asset(obj):
    return {
        "id": str(obj.id),
        "name": obj.name,
        "sha": obj.checksum,
        "kind": obj.kind if isinstance(obj, File) else "parsed",
        "version": obj.version if isinstance(obj, File) else None,
    }


def binding(rt, owner, spec, app, headers):
    cid = spec.conversation_id
    text = spec.text.strip()
    request_hash = hashlib.sha256(
        spec.model_dump_json(exclude={"sheet"} if spec.sheet is None else set()).encode()
    ).hexdigest()
    with Session(rt.engine) as db:
        own(db, owner[0], cid)
        old = db.scalar(
            select(Job).filter_by(conversation_id=cid, submission_id=spec.submission_id)
        )
        if old:
            require(old.params.get("fingerprint") == request_hash, "submission_conflict", 409)
            return old.id
        kind = route(text, bool(spec.inputs))
        if kind in ("analysis", "chat"):
            return {"route": kind}
        if kind == "clarify":
            return clarify("请说明要处理哪份材料，以及希望得到什么结果。")
        out = formats(text, kind)
        if (
            kind == "edit"
            and not re.search(r"word|docx|pdf|ppt|演示稿", text, re.IGNORECASE)
            and re.search(r"第\s*\d+\s*页", text)
        ):
            out = ["pptx"]
        target = re.split("生成|制作|输出|导出", text.lower(), maxsplit=1)
        short = bool(fu.SHORTEN.search(text) and "pptx" in out)
        script = bool(fu.SPEECH.search(text))
        if script and re.search("pdf|xlsx", text.lower().split("讲稿")[-1]):
            return clarify("逐页讲稿目前支持 Word，请确认。")
        advanced = spec.sheet is not None or (
            len(target) == 2
            and (
                re.search("xlsx|excel", target[1])
                or (
                    kind == "compute"
                    and re.search(
                        "合格率|分组|中位数|方差|标准差|同比|环比|按月|交叉|重算|csv|贡献度|排名",
                        text,
                        re.IGNORECASE,
                    )
                )
            )
        )
        if (
            spec.workspace
            and kind == "compute"
            and len(target) == 2
            and re.search("筛选|合并|关联|去重|交叉|排序|升序|降序|重命名|新增|删除|工作表", text)
        ):
            advanced = True
        answer_sheet = (
            (not spec.inputs or spec.inputs[0].startswith("answer:"))
            and (fu.follow(text) or fu.abbreviated(normalize(text)) or fu.table_export(text))
            and (bool(re.search("excel|xlsx", text, re.IGNORECASE)) or fu.table_export(text))
            and kind != "compute"
        )
        if answer_sheet:
            out = ["xlsx"]
        if not out and not advanced and not answer_sheet:
            return clarify("目前可交付 Word、PPTX 或 PDF，请明确选择所需格式。")
        require(len(set(spec.inputs)) == len(spec.inputs), "duplicate_input", 422)
        options = list(
            db.scalars(
                select(File)
                .join(Job)
                .where(Job.conversation_id == cid, Job.status == "succeeded")
                .order_by(File.created_at.desc(), File.slot)
            )
        )
        options.extend(db.scalars(select(Attachment).filter_by(conversation_id=cid)))
        ids = {str(o.id): o for o in options}
        chosen = []
        transient = {}
        rank = {}
        for key in spec.inputs:
            require(0 < len(key) <= 96, "invalid_reference", 422)
            try:
                ref = str(UUID(key))
            except ValueError:
                ref = key
            rank[ref] = len(rank)
            if ref.startswith("answer:"):
                from app.db.models import ConversationMessage

                require(len(spec.inputs) == 1 and not spec.sheet, "invalid_reference", 422)
                msg = db.scalar(
                    select(ConversationMessage).filter_by(
                        conversation_id=cid, id=UUID(ref[7:]), role="assistant", status="completed"
                    )
                )
                require(msg, "message_missing", 404)
                return answer_binding(
                    msg,
                    spec,
                    request_hash,
                    out or (["xlsx"] if "excel" in text.lower() else []),
                    app,
                    headers,
                )
            if ref in ids:
                chosen.append(ids[ref])
            else:
                item = rt.files.find(owner, key)
                require("blocks" in item, "processing", 409)
                transient[key] = item
        history = bool(re.search("上一份|上次|刚才|之前|历史|那份|前一份", text))
        version = requested_version(text)
        if version == 0:
            return clarify("请指定有效的版本号。")
        named = [o for o in options if named_source(text, o.name)]
        remaining = text.casefold()
        for name in sorted(
            {o.name for o in named} | {i["name"] for i in transient.values()}, key=len, reverse=True
        ):
            if named_source(text, name):
                remaining = remaining.replace(name.casefold(), "")
        if FILE_SUFFIX.search(remaining):
            return clarify("未匹配到指定文件，请选择本会话中的准确来源。")
        if len({o.id for o in chosen}) != len(chosen):
            return clarify("请勿重复选择同一版本。")
        if (
            spec.inputs
            and named
            and not {o.name.casefold() for o in named}.issubset(
                {o.name.casefold() for o in chosen}
                | {i["name"].casefold() for i in transient.values()}
            )
        ):
            return clarify("文件名与所选文件不一致，请确认。")
        from app.db.models import ConversationMessage as Message

        answer = None
        original = bool(fu.ORIGINAL.search(text))
        result_ref = bool(fu.RESULT.search(text))
        explicit_answer = bool(fu.ANSWER.search(text))
        brief = fu.abbreviated(normalize(text))
        if not spec.inputs and not named and not version and not script and not short:
            if original and not explicit_answer:
                candidates = [o for o in options if not isinstance(o, File) or o.kind == "original"]
                if len(candidates) != 1:
                    return clarify("请选择本会话中要处理的原始附件。")
                named = candidates
            elif result_ref and not explicit_answer:
                history = True
            elif (
                kind in ("generate", "rebuild", "convert")
                and (explicit_answer or brief or fu.follow(text) or fu.table_export(text))
                and not needs_source(text)
                and not re.search("多份|联合|合并|这份文件", text)
            ):
                answer = db.scalar(
                    select(Message)
                    .filter_by(conversation_id=cid, role="assistant", status="completed")
                    .where(Message.body.op("~")(r"\S"))
                    .order_by(Message.position.desc())
                    .limit(1)
                )
                if explicit_answer and not answer:
                    return clarify("此对话中还没有可导出的回答。")
                if not explicit_answer and not fu.REFERENCE.search(text):
                    latest = next(
                        (o for o in options if isinstance(o, File) and o.kind == "result"), None
                    )
                    if latest and (not answer or latest.created_at > answer.created_at):
                        # A format export is another representation of the answer, not a new topic.
                        job = db.get(Job, latest.job_id)
                        if not answer or job.params.get("answer_id") != str(answer.id):
                            answer = None
                            if brief:
                                history = True
                if (
                    not answer
                    and not options
                    and (
                        brief
                        or answer_sheet
                        or fu.REFERENCE.search(text)
                        or re.search("形式|版本", text)
                    )
                ):
                    return clarify("请提供要导出的回答或选择本会话的文件。")
        if answer:
            return answer_binding(answer, spec, request_hash, out, app, headers)
        if answer_sheet:
            return clarify("请先提供要整理为表格的回答，或明确指定工作簿和计算范围。")
        if (
            not version
            and not history
            and not spec.inputs
            and not named
            and not script
            and kind == "generate"
            and fu.follow(text)
            and re.search("形式|版本|另存为", text)
        ):
            results = [o for o in options if isinstance(o, File) and o.kind == "result"]
            if not results:
                return clarify("请先提供要导出的内容。")
            if len(results) > 1 and results[0].job_id == results[1].job_id:
                return clarify("请明确选择一种来源文件。")
            named = results[:1]
            if out == ["pdf"] and named[0].name.lower().endswith(".docx"):
                kind = "convert"
        history = (
            history or short or script and out == ["docx"] or kind == "edit" and "保留" in text
        )
        if not spec.inputs:
            if named:
                if len({o.name.casefold() for o in named}) < len(named):
                    return clarify("文件重名，请选择准确的文件或版本。")
                chosen = named
            elif history or version:
                results = [o for o in options if isinstance(o, File) and o.kind == "result"]
                if script or short or kind == "edit" and "pptx" in out:
                    results = [o for o in results if o.name.lower().endswith(".pptx")]
                elif kind in ("convert", "edit"):
                    results = [o for o in results if o.name.lower().endswith(".docx")]
                if version:
                    results = [o for o in results if o.version == version]
                    if len(results) != 1:
                        return clarify("请指定文件及版本。")
                if not results:
                    return clarify("未找到对应的历史成果，请选择文件。")
                if len(results) > 1 and results[0].job_id == results[1].job_id:
                    results = [
                        o
                        for o in results
                        if o.job_id == results[0].job_id
                        and any(
                            o.name.endswith("." + fmt)
                            for fmt in (["docx"] if kind in ("convert", "edit") else out)
                        )
                    ]
                    if len(results) != 1:
                        return clarify("上一份有多个格式，请选择原稿。")
                chosen = results[:1]
            elif kind != "generate" or needs_source(text):
                if len(options) != 1:
                    return clarify("请明确选择要处理的文件，或上传所需材料。")
                before = re.split("生成|制作|输出|转换|转为|转成|整理成", text.lower())[0]
                if any(
                    label in before and not options[0].name.lower().endswith(ext)
                    for label, ext in (
                        ("word", ".docx"),
                        ("ppt", ".pptx"),
                        ("pdf", ".pdf"),
                        ("excel", ".xlsx"),
                    )
                ):
                    return clarify("当前文件与指定的来源格式不符，请选择原文件。")
                chosen = options
        if (
            not spec.inputs
            and not named
            and history
            and not version
            and re.search("历史|之前", text)
            and len(results) > 1
        ):
            return clarify("有多份历史成果，请指定名称或版本。")
        if version and any(getattr(o, "version", None) != version for o in chosen):
            return clarify("所选文件与指定版本不一致。")
        if len(chosen) + len(transient) > 5:
            return clarify("请将处理范围缩小到五份文件以内。")
        sources = []
        for obj in chosen:
            source = asset(obj)
            if isinstance(obj, File):
                storage.check(obj)
            else:
                source["blocks"] = load_file(obj)["blocks"]
            sources.append(source)
        for key, item in transient.items():
            blocks = item["blocks"]
            sources.append(
                {
                    "id": key,
                    "name": item["name"],
                    "kind": "current",
                    "version": None,
                    "blocks": blocks,
                    "sha": hashlib.sha256(json.dumps(blocks).encode()).hexdigest(),
                }
            )
        if spec.inputs:
            sources.sort(key=lambda s: rank.get(s["id"], len(rank)))
        if script and out == ["docx"]:
            if (
                len(sources) != 1
                or not sources[0]["name"].lower().endswith(".pptx")
                or "blocks" in sources[0]
            ):
                return clarify("请选择一份可读取的 PPTX 作为逐页讲稿来源。")
            return {
                "fingerprint": request_hash,
                "intent": "convert",
                "speech": True,
                "response_kind": "none",
                "steps": ["source.read", "word.write"],
                "formats": out,
                "inputs": sources,
                "previous_id": None,
                "reserve": OUTPUT_BYTES,
            }, Live(text, sources, app, headers)
        if short and (len(sources) != 1 or not sources[0]["name"].lower().endswith(".pptx")):
            return clarify("请选择一份要精简的演示稿。")
        if advanced:
            return report(spec, sources, request_hash, app, headers)
        if len(sources) > 1 and kind in ("edit", "convert"):
            return clarify("请指定一份待修改或转换的原件。")
        if not sources and kind != "generate":
            return clarify("请先选择一份文件。")
        if re.search("联合|合并|对比|多份", text) and len(sources) < 2:
            return clarify("请明确选中要综合处理的多份文件。")
        if (
            sources
            and any(s["name"].lower().endswith(".xlsx") for s in sources)
            and kind not in {"convert", "edit"}
        ):
            kind = "compute"
        if kind == "generate" and sources:
            kind = "rebuild"
        slide_total = None
        slides = "pptx" in out
        if slides:
            from .slides import edit_spec, requested_total

            if kind != "edit":
                try:
                    slide_total = requested_total(text)
                except Reject:
                    return clarify("请指定一个 4 至 16 页的幻灯片总页数（含封面）。")

            if kind == "edit":
                if not sources[0]["name"].lower().endswith(".pptx") or not edit_spec(text):
                    return clarify(
                        "请选择 PPTX 原件，说明如将第2页标题改为《交接记录》、第2页“甲”改为“乙”或将第3页移动到第2页。"
                    )
            elif kind == "convert":
                if re.search("保真|原样|保持排版|全文|逐字|不删减|完整转换", text):
                    return clarify("只能按内容重构演示稿，不保证原版式。")
                kind = "compute" if sources[0]["name"].lower().endswith(".xlsx") else "rebuild"
            if kind == "compute" and len(sources) != 1:
                return clarify("请指定一份工作簿和数值列。")
        if (
            kind == "convert"
            and out == ["docx"]
            and sources[0]["name"].lower().endswith((".pdf", ".pptx"))
        ):
            if re.search("保真|原样|保持排版", text):
                return clarify("只能提取并重排文字，不能保证原版式。")
            if (
                sources[0]["name"].lower().endswith(".pptx")
                and re.search("手册|整理|重构|总结", text)
                and not re.search("全文|逐字|不删减|完整转换", text)
            ):
                kind = "rebuild"
        original = kind in ("edit", "convert", "compute")
        if original and any(s["kind"] in ("parsed", "current") for s in sources):
            return clarify(
                "此操作需要原件，请重新上传并选择保留原件。现有解析文本仍可用于内容重构。"
            )
        if kind == "compute" and any(not s["name"].lower().endswith(".xlsx") for s in sources):
            return clarify("请指定 XLSX 原件及待统计的数值列。")
        pages_to_word = (
            kind == "convert"
            and out == ["docx"]
            and sources[0]["name"].lower().endswith((".pdf", ".pptx"))
        )
        if (
            not pages_to_word
            and not slides
            and kind in ("convert", "edit")
            and not sources[0]["name"].lower().endswith(".docx")
        ):
            return clarify("本阶段仅可修改 Word 原件或将其文字重排为 PDF。")
        if (
            kind == "convert"
            and not pages_to_word
            and (out != ["pdf"] or re.search("保真|原样|保持排版", text))
        ):
            return clarify("目前只支持 Word 文本重排为 PDF，不保证版式保真。")
        if kind == "edit" and not slides and "docx" not in out:
            out.insert(0, "docx")
        if any(s["name"].lower().endswith((".jpg", ".webp", ".jpeg", ".png")) for s in sources):
            return clarify("图片理解请使用原对话，暂不自动将图像写入办公文件。")
        previous = None
        if (kind == "edit" or short) and sources[0]["kind"] == "result":
            previous = sources[0]["id"]
        if kind == "edit" and re.search("保真|原样|保持排版", text):
            return clarify("可生成文字修订版，暂不提供复杂排版保真编辑。")
        if kind == "compute" and re.search(
            "中位数|极差|方差|标准差|同比|环比|分位数|增长率|筛选|按月|分组", text
        ):
            return clarify("目前仅支持指定列的样本数、合计、平均、最小值和最大值。")
        fixed = re.search(
            "固定统计|标准统计|固定模板|标准模板|只统计|无需分析|不含分析|数据统计报告模板", text
        )
        analytical = re.search("智能分析|分析报告|结论|解读|洞察|分析建议", text)
        deterministic = kind == "convert" or (kind == "compute" and (fixed or not analytical))
        if slides:
            if kind == "compute" and fixed:
                return clarify("PPT 需规划演示内容。若只需固定统计，请选 Word 或 PDF。")
            deterministic = kind == "edit"
        if kind == "compute" and not deterministic and len(sources) != 1:
            return clarify("智能分析请指定一份工作簿，多个工作簿可分别生成固定统计。")
        steps = (["source.read"] if sources else []) + (
            ["sheet.compute"] if kind == "compute" else []
        )
        if not deterministic:
            steps += ["report.build"]
        if slides:
            steps += ["slides.write"] + (["slides.pdf"] if "pdf" in out else [])
            if script:
                steps += ["word.write"]
        else:
            steps += ["word.write" if fmt == "docx" else "pdf.write" for fmt in out]
        args = {
            "fingerprint": request_hash,
            "intent": kind,
            **({"speech": True} if script else {}),
            **({"slide_total": slide_total} if slide_total else {}),
            "response_kind": "none"
            if deterministic
            else ("slides" if slides else "metrics" if kind == "compute" else "content"),
            "inputs": [{k: v for k, v in s.items() if k != "blocks"} for s in sources],
            "steps": steps,
            "formats": out,
            "previous_id": previous,
            "reserve": len(out) * OUTPUT_BYTES,
        }
        return args, Live(text, sources, app, headers)


def answer_binding(msg, spec, fingerprint, out, app, headers):
    if out not in (["docx"], ["pdf"], ["pptx"], ["docx", "pdf"], ["xlsx"]) or not msg.body.strip():
        return clarify("请选择要导出的回答和目标格式。")
    rewrite = (
        bool(re.search("改写|精简|重写|重新组织|扩展|提炼|总结|整理成报告", spec.text))
        or "pptx" in out
    )
    if rewrite and "xlsx" in out:
        return clarify("仅能将历史回答转为表格。重新计算请提供工作簿。")
    source = {
        "id": "answer:" + str(msg.id),
        "name": "历史回答",
        "kind": "answer",
        "version": None,
        "sha": hashlib.sha256(msg.body.encode()).hexdigest(),
    }
    steps = (
        ["source.read"]
        + (["report.build"] if rewrite else [])
        + [
            {
                "pptx": "slides.write",
                "docx": "word.write",
                "pdf": "pdf.write",
                "xlsx": "sheet.report",
            }[x]
            for x in out
        ]
    )
    args = {
        "fingerprint": fingerprint,
        "answer_id": str(msg.id),
        "intent": "rebuild" if rewrite else "convert",
        "formats": out,
        "steps": steps,
        "inputs": [source],
        "previous_id": None,
        "reserve": len(out) * OUTPUT_BYTES,
        "response_kind": "slides" if "pptx" in out else "content" if rewrite else "none",
    }
    if "pptx" in out:
        from .slides import requested_total

        try:
            args["slide_total"] = requested_total(spec.text)
        except Reject:
            return clarify("请指定一个 4 至 16 页的幻灯片总页数（含封面）。")
    return args, Live(spec.text, [source | {"blocks": [["", msg.body]]}], app, headers)

"""Conversation follow-ups are resolved inside one authorized thread."""

import re

from . import tools

OFFICE = re.compile(
    r"word|docx|ppt|幻灯片|演示稿|课件|pdf|excel|xlsx|表格|办公|文档|文件|讲稿", re.IGNORECASE
)
SPEECH = re.compile("讲稿|解说稿|演讲词|讲解词")
SHORTEN = re.compile(r"精简|浓缩|压缩到|缩减|压缩至")
REFERENCE = re.compile(
    r"刚才|刚刚|上述|上面|上文|前面|这段|这个模块|上一条|上条|刚写|刚说|这段|回复|回答|以上|刚做|那段"
)
DELIVERY = re.compile(
    r"(?:以|用|按|换成|给我|来个|来份|发我|发一份|给一份|给个|要一份|另存为|保存为|提供|输出|导出|转成|做成|整理成|制成|生成|总结为|整理为|转为|做个|做一个|做一份|制作|创建|写一份).{0,24}(?:word|docx|pdf|ppt|演示稿|excel|xlsx|报告|讲稿)|(?:word|pdf|pptx?|excel|xlsx)(?:版|格式|形式).{0,6}(?:发|给|下载)",
    re.IGNORECASE,
)


def consultation(t):
    return bool(
        OFFICE.search(t)
        and (
            re.search(
                r"有.{0,12}能力[吗？?。]?$|能做什么|支持哪些|支持什么|可以做什么|能否直接|是否支持",
                t,
            )
            or re.search(r"(能|可不可以|可以|支持|会|行不行).{0,38}(吗|么|嘛|[？?])", t)
            or re.search(
                r"^(?:请问)?(?:你们?|平台|系统)?(?:能不能|可否|能否|会不会|能|可以|支持|会)(?!帮|给|替|否帮)",
                t,
            )
        )
        and not re.search("帮我|替我|请帮|给我", t)
    )


def capabilities(available):
    names = [
        label
        for key, label in [
            ("word.write", "Word"),
            ("slides.write", "PPTX 演示文稿"),
            ("sheet.report", "Excel 表格与分析"),
            ("pdf.write", "PDF"),
        ]
        if available and key in tools.REGISTRY
    ]
    return names


def description(available):
    names = capabilities(available)
    if not names:
        return "当前会话未开放办公文件生成工具。"
    return (
        "当前工作台支持生成并下载："
        + "、".join(names)
        + "。请告诉我主题、用途和所需格式，也可以上传材料并说明整理要求。格式转换以可提取的文本为主，不能保证原版式。"
    )


def hint(available):
    names = capabilities(available)
    if not names:
        return "当前会话未开放办公文件生成工具。"
    return (
        "你是华芯 AI 工作台助手。平台已授权的办公工具能实际生成以下可下载文件："
        + "、".join(names)
        + "。能力咨询请直接依据此清单回答，说明如何提供主题或附件。不可否认已开放能力，不虚构已生成文件或下载链接。只有工作台实际交付才算完成。"
    )


def follow(t):
    return bool(
        REFERENCE.search(t)
        or re.search(r"形式|版本|发我|给我|来份|给个|发给|换成|另存|导出|保存为|^(再)?来个", t)
    )


# No topic or input is named. Keep a fresh "生成一份培训PPT" independent.
ELLIPSIS = re.compile(
    r"(?:请|帮我|麻烦|再|给我|把它|将其)*(?:整理[成为]|做成|制成|转换?[为成]|导出为?|以|用|换成|另存为|输出为?|生成|制作|来份|给我)"
    r"(?:一份|一个|个)?(?:[0-9一二三四五六七八九十]+[页张]的?)?"
    r"(?:pptx?|演示稿|word|docx|pdf|excel|xlsx|表格)(?:版本?|形式|格式|文件)?(?:发给我|发我|给我|供下载|下载)?[。！!]*",
    re.IGNORECASE,
)
ORIGINAL = re.compile("附件|原件|原稿|原文档|原文件|原始材料|上传的|源文件")
RESULT = re.compile("生成的|生成过的|上一份|上份|上一版|最新一版|成品|成果|上次生成|刚做的")
ANSWER = re.compile("回答|回复|答复|上条消息|上一条消息")


def abbreviated(text):
    return bool(ELLIPSIS.fullmatch(re.sub(r"\s+", "", text)))


def table_export(text):
    return bool(
        re.search(
            r"(?:做成|转成|转换为|整理[成为]|制成|导出为?)\s*(?:一[份个张])?\s*(?:excel\s*)?表格",
            text,
            re.IGNORECASE,
        )
    )

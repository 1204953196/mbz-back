"""销售答复正文。原始标题、文档编号等仍由会话记录单独保存。"""

import re

UNCONFIRMED = "这项信息暂时无法确认，请联系工作人员核实。"
CONTACT_OPTION = "如需工作人员回复，您也可以留下联系方式。"

# 部分旧知识库片段已含编辑说明或引用尾注。仅清理明确的引述，保留合同条件等正文。
_SOURCE_NOTE = re.compile(
    r"^[ \t]*(?:来源|参考来源|资料来源|出处|参考资料)[ \t]*[：:][^\n]*(?:\n|$)"
    r"|[ \t]*(?:来源|出处)[ \t]*[：:][ \t]*(?:FAQ|资料)?《[^》\n]+》",
    re.MULTILINE | re.IGNORECASE,
)
_ATTRIBUTION = re.compile(
    r"(^|[。！？])[ \t]*(?:根据|依据|按照?|据)?(?:现有|相关|课程|班型|官方|原)?"
    r"(?:资料|原稿|知识库|FAQ)(?:里|中|上)?"
    r"(?:(?:的?(?:显示|记载|提到|写明|介绍|说明|所述))?[，,：:]|说(?!明)[，,：:]?)"
    r"[ \t]*",
    re.MULTILINE | re.IGNORECASE,
)


def answer_body(text: str) -> str:
    text = _SOURCE_NOTE.sub("", text)
    return _ATTRIBUTION.sub(r"\1", text).strip()

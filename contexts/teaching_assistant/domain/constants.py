"""teaching_assistant 领域常量（02 文档 §3/§4，06 任务卡 §3/§4）。

阈值与 top_k 提供默认值，具体值可由用例构造参数覆盖，禁止散落魔法数字。
"""

from __future__ import annotations

#: 切块单块上限（06 任务卡 §3）
CHUNK_MAX_CHARS = 800

#: 相邻块重叠字符数（06 任务卡 §3）
CHUNK_OVERLAP_CHARS = 50

#: 关键词检索集合名（06 任务卡 §4.1）
COLLECTION_NAME = "teaching_assistant_chunks"

#: PDF 向量索引集合名
VECTOR_COLLECTION_NAME = "teaching_assistant_pdfs"

#: PDF 向量检索的 cosine 阈值；无关问题通常落在 0.26~0.37
VECTOR_SCORE_THRESHOLD = 0.45

#: 默认召回条数（06 任务卡 §4.2，可由调用方覆盖）
DEFAULT_TOP_K = 5

#: 默认检索置信度阈值（02 文档 §6.4；可由调用方覆盖）
DEFAULT_SCORE_THRESHOLD = 0.35

#: 低置信度 / 无命中时的固定兜底话术（06 任务卡 §4.2）
FALLBACK_ANSWER = "抱歉，我目前无法根据课件内容回答这个问题，请换个问法或联系老师补充资料。"

#: 二级检索阈值：一级（主阈值）无命中时的候选下限，交给 LLM 裁决是否相关
FALLBACK_SCORE_THRESHOLD = 0.30

#: 程序摘录兜底时，单条片段的最大展示字数
EXTRACT_MAX_CHARS = 300

#: 程序摘录兜底（LLM 不可用）时的说明前缀，让用户知道答案未经模型润色
EXTRACT_NOTICE = "（大模型暂时不可用，以下为课件原文摘录）"

#: 多轮上下文：注入 prompt 的最近消息条数上限
HISTORY_LIMIT = 6

#: 多轮上下文：单条历史消息注入 prompt 时的截断长度
HISTORY_MESSAGE_MAX_CHARS = 200

#: 允许注入 prompt 的历史角色
HISTORY_ROLES = ("user", "assistant")

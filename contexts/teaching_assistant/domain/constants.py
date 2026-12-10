"""teaching_assistant 领域常量（02 文档 §3/§4，06 任务卡 §3/§4）。

阈值与 top_k 提供默认值，具体值可由用例构造参数覆盖，禁止散落魔法数字。
"""

from __future__ import annotations

#: 切块单块上限（06 任务卡 §3）
CHUNK_MAX_CHARS = 800

#: 相邻块重叠字符数（06 任务卡 §3）
CHUNK_OVERLAP_CHARS = 50

#: 检索集合名（06 任务卡 §4.1）
COLLECTION_NAME = "teaching_assistant_chunks"

#: 默认召回条数（06 任务卡 §4.2，可由调用方覆盖）
DEFAULT_TOP_K = 5

#: 默认检索置信度阈值（02 文档 §6.4；可由调用方覆盖）
DEFAULT_SCORE_THRESHOLD = 0.35

#: 低置信度 / 无命中时的固定兜底话术（06 任务卡 §4.2）
FALLBACK_ANSWER = "抱歉，我目前无法根据课件内容回答这个问题，请换个问法或联系老师补充资料。"

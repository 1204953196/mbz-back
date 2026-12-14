"""学情分析领域常量。

本模块只承载确定性统计规则，不依赖任何框架或数据库。
"""

from __future__ import annotations

#: 薄弱点使用严格小于阈值；正确率恰好 60% 不属于薄弱点。比较用未取整的原始比率。
WEAK_POINT_THRESHOLD = 0.60

#: 薄弱点最多返回数量。
WEAK_POINT_LIMIT = 3

#: 每个薄弱点最多保留的错题主题数，避免提示词过长和接口响应膨胀。
WEAK_TOPIC_LIMIT = 3

#: 每个章节最多返回的趋势点数；只保留最近的自然日，避免长周期学生把响应撑爆。
TREND_POINT_LIMIT_PER_CHAPTER = 30

#: 需要进入主观题平均分计算的题型。
SUBJECTIVE_QUESTION_TYPES = frozenset({"short_answer", "scenario"})

#: 对外返回的 0～1 比率保留位数。
RATIO_DECIMALS = 4

#: 内部统计口径版本。算法调整时递增，用于日志排查，不进入 API 响应。
ANALYTICS_VERSION = "v1"

#: 少于该作答数时记录低样本告警；只记日志，不改变薄弱点判定。
LOW_SAMPLE_COUNT = 5

#: 题型中文名，只用于面向学生的兜底文案；接口字段仍返回原始枚举值。
QUESTION_TYPE_LABELS = {
    "multi_choice": "多选题",
    "single_choice": "单选题",
    "short_answer": "论述题",
    "scenario": "场景题",
    "code_fill": "代码填空",
}

#: 兜底文案判定“样本过少”的作答数下限。
FALLBACK_MIN_SAMPLE = 3

#: 兜底文案中单个错题主题的截断长度，避免一句话撑破前端卡片。
FALLBACK_TOPIC_CHARS = 12

#: 兜底文案最多引用的错题主题数。
FALLBACK_TOPIC_LIMIT = 2

#: 最近正确率比整体低该差值时，兜底文案提示近期下滑。
FALLBACK_RECENT_DROP = 0.15

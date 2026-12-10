"""学情分析领域常量。

本模块只承载确定性统计规则，不依赖任何框架或数据库。
"""

from __future__ import annotations

from datetime import timedelta, timezone

#: 薄弱点使用严格小于阈值；正确率恰好 60% 不属于薄弱点。
WEAK_POINT_THRESHOLD = 0.60

#: 薄弱点最多返回数量。
WEAK_POINT_LIMIT = 3

#: 需要进入主观题平均分计算的题型。
SUBJECTIVE_QUESTION_TYPES = frozenset({"short_answer", "scenario"})

#: 对外返回的 0～1 比率保留位数。
RATIO_DECIMALS = 4

#: 中国标准时间固定为 UTC+8，与数据库 UTC 存储口径配合。
CHINA_TZ = timezone(timedelta(hours=8), name="UTC+8")

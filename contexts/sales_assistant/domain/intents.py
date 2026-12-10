"""02 §3.2 冻结的营销意图取值。"""

from enum import StrEnum


class SalesIntent(StrEnum):
    """营销咨询意图。"""

    DIRECTION_GUIDE = "direction_guide"
    COURSE_INTRO = "course_intro"
    ENROLLMENT_FAQ = "enrollment_faq"
    STUDY_FAQ = "study_faq"
    LEAD_CAPTURE = "lead_capture"

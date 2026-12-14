"""19 张表的 ORM 模型（02 文档 §4，组长唯一 DDL 出口）。

同步缓存表（由既有课程系统同步而来，只读，组长维护）：
    documents / chapters / videos / courses /
    students / student_courses / student_video_progress
业务表：
    leads（组员2） / practice_sessions、practice_questions、practice_answers（组员1）
    sales_messages（组员2 独占） / teaching_messages（组员3 独占）

D-17：营销与助教**分表存储**，表名即归属，因此两表都没有 `source` 列。

命名：DB 列 snake_case，API 层 camelCase，转换只在 Pydantic schema 层做。
"""

from shared.infrastructure.db.models.admin import AdminAuditLog, AdminUser
from shared.infrastructure.db.models.chapters import Chapter
from shared.infrastructure.db.models.courses import Course
from shared.infrastructure.db.models.documents import Document
from shared.infrastructure.db.models.kb import (
    KbChunk,
    KbDocument,
    KbIndexVersion,
    KbRetrievalSetting,
)
from shared.infrastructure.db.models.leads import Lead
from shared.infrastructure.db.models.practice_answers import PracticeAnswer
from shared.infrastructure.db.models.practice_questions import PracticeQuestion
from shared.infrastructure.db.models.practice_sessions import PracticeSession
from shared.infrastructure.db.models.question_pool import QuestionPool
from shared.infrastructure.db.models.sales_messages import SalesMessage
from shared.infrastructure.db.models.student_courses import StudentCourse
from shared.infrastructure.db.models.student_video_progress import StudentVideoProgress
from shared.infrastructure.db.models.students import Student
from shared.infrastructure.db.models.teaching_messages import TeachingMessage
from shared.infrastructure.db.models.videos import Video

__all__ = [
    "AdminAuditLog",
    "AdminUser",
    "Chapter",
    "Course",
    "Document",
    "KbChunk",
    "KbDocument",
    "KbIndexVersion",
    "KbRetrievalSetting",
    "Lead",
    "PracticeAnswer",
    "PracticeQuestion",
    "PracticeSession",
    "QuestionPool",
    "SalesMessage",
    "Student",
    "StudentCourse",
    "StudentVideoProgress",
    "TeachingMessage",
    "Video",
]

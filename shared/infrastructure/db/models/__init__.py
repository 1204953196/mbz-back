"""13 张表的 ORM 模型（02 文档 §4，唯一 DDL 出口）。

同步缓存表（外部课程系统，只读，组长维护）：
    documents / chapters / videos / video_annotations / courses /
    students / student_courses / student_video_progress
业务表：
    leads（组员2） / practice_sessions、practice_questions、practice_answers（组员1）
    conversation_messages（组员2、组员3 各写自己的 source）

命名：DB 列 snake_case，API 层 camelCase，转换只在 Pydantic schema 层做。
"""

from shared.infrastructure.db.models.chapters import Chapter
from shared.infrastructure.db.models.conversation_messages import ConversationMessage
from shared.infrastructure.db.models.courses import Course
from shared.infrastructure.db.models.documents import Document
from shared.infrastructure.db.models.leads import Lead
from shared.infrastructure.db.models.practice_answers import PracticeAnswer
from shared.infrastructure.db.models.practice_questions import PracticeQuestion
from shared.infrastructure.db.models.practice_sessions import PracticeSession
from shared.infrastructure.db.models.student_courses import StudentCourse
from shared.infrastructure.db.models.student_video_progress import StudentVideoProgress
from shared.infrastructure.db.models.students import Student
from shared.infrastructure.db.models.video_annotations import VideoAnnotation
from shared.infrastructure.db.models.videos import Video

__all__ = [
    "Chapter",
    "ConversationMessage",
    "Course",
    "Document",
    "Lead",
    "PracticeAnswer",
    "PracticeQuestion",
    "PracticeSession",
    "Student",
    "StudentCourse",
    "StudentVideoProgress",
    "Video",
    "VideoAnnotation",
]

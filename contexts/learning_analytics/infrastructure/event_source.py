"""学情事件订阅的数据库适配器。

当前项目还没有统一消息总线，因此这里把上游已经持久化的事实转换成学情模块
自己的领域事件，作为可替换的兼容事件源。未来接入真实事件总线时，新增一个
实现 AnalyticsEventPort 的 adapter 即可，application 和 API 无需修改。

「学生买了几门课、有多少课件」必须来自课程平台真实接口：本地
`student_courses` / `videos` 缓存表在真实部署里没有写入方，读它们只会得到 0。
因此事件源可以接收一个可选的 `CourseCatalogPort`；不传时退化为只读本地缓存，
保证离线测试与降级路径可用。

适配器只执行 SELECT，不读取或修改其他 context 的业务对象，也不写上游表。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from contexts.learning_analytics.domain.events import (
    AnalyticsEvent,
    AnswerGraded,
    CourseEnrolled,
    StudentSeen,
    VideoAvailable,
    VideoCompleted,
)
from contexts.learning_analytics.domain.models import CatalogVideo, CourseCatalog
from contexts.learning_analytics.domain.ports import CourseCatalogPort
from shared.common.exception.base import InternalErrorException, UnauthorizedException
from shared.infrastructure.db.models.chapters import Chapter
from shared.infrastructure.db.models.practice_answers import PracticeAnswer
from shared.infrastructure.db.models.practice_questions import PracticeQuestion
from shared.infrastructure.db.models.practice_sessions import PracticeSession
from shared.infrastructure.db.models.student_courses import StudentCourse
from shared.infrastructure.db.models.student_video_progress import StudentVideoProgress
from shared.infrastructure.db.models.videos import Video
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


def _stem(content: object) -> str | None:
    """从题目 JSON 中提取不含答案的题干，并限制传给归因链的长度。"""
    if not isinstance(content, dict):
        return None
    value = content.get("stem")
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text[:160] or None


class EventSource:
    """把数据库事实与课程平台目录重放为学情领域事件。"""

    def __init__(
        self,
        session: Session,
        catalog: CourseCatalogPort | None = None,
    ) -> None:
        self.db = session
        self.catalog = catalog

    def subscribe(self, student_id: str) -> Iterable[AnalyticsEvent]:
        """订阅一个学生的事件。

        现有实现一次性读取当前事实并返回事件序列；真实消息总线 adapter 可以
        用同样的 subscribe 签名改成持续投递。数据库异常统一转换为项目语义
        异常，不把 SQL 细节暴露给 API。
        """
        try:
            return self._events(student_id)
        except SQLAlchemyError as exc:
            raise InternalErrorException("学情事件读取失败，请稍后重试") from exc

    def _events(self, student_id: str) -> tuple[AnalyticsEvent, ...]:
        """按稳定顺序生成事件，确保相同数据每次投影结果一致。

        这里刻意不查 `students` 表做存在性校验：课程平台已登录但本地尚未同步的
        学生属于正常状态，投影出来就是空快照（计数 0、比率 null），由应用层
        直接返回空画像，而不是 404。
        """
        events: list[AnalyticsEvent] = [
            StudentSeen(event_id=f"student:{student_id}", student_id=student_id)
        ]
        catalog = self._catalog(student_id)
        if catalog is None:
            # 没有可用上游会话（离线、未登录、上游暂时不可用）时退回本地缓存。
            courses = self._cached_courses(student_id)
            events.extend(
                CourseEnrolled(
                    event_id=f"course:{student_id}:{course_id}",
                    student_id=student_id,
                    course_id=course_id,
                )
                for course_id in courses
            )
            if courses:
                events.extend(self._cached_videos(student_id, courses))
            events.extend(self._answers(student_id, {}))
            return tuple(events)

        purchased = tuple(course.course_id for course in catalog.courses)
        events.extend(
            CourseEnrolled(
                event_id=f"course:{student_id}:{course_id}",
                student_id=student_id,
                course_id=course_id,
            )
            for course_id in purchased
        )
        events.extend(self._catalog_videos(student_id, catalog, purchased))
        events.extend(self._progress(student_id, purchased))
        events.extend(self._answers(student_id, _video_index(catalog)))
        return tuple(events)

    def _catalog(self, student_id: str) -> CourseCatalog | None:
        """读取课程平台目录；只有凭证失效会向上抛出，其余失败降级本地缓存。

        学情看板是整页数据，课程平台抖动不应该让画像、趋势、薄弱点一起消失。
        日志只记错误类型，不记学生 ID 和 token。
        """
        if self.catalog is None:
            return None
        try:
            return self.catalog.load(student_id)
        except UnauthorizedException:
            raise
        except Exception as exc:
            logger.warning(
                "event=analytics_catalog_failed",
                error_type=type(exc).__name__,
            )
            return None

    def _cached_courses(self, student_id: str) -> tuple[str, ...]:
        """本地缓存的已购课程，仅在无法读取上游时使用。"""
        return tuple(
            self.db.scalars(
                select(StudentCourse.course_id)
                .where(StudentCourse.student_id == student_id)
                .distinct()
                .order_by(StudentCourse.course_id)
            )
        )

    def _catalog_videos(
        self,
        student_id: str,
        catalog: CourseCatalog,
        purchased: tuple[str, ...],
    ) -> list[AnalyticsEvent]:
        """按真实课件的章节归属生成视频可用事件。"""
        scopes = set(purchased)
        seen: set[str] = set()
        events: list[AnalyticsEvent] = []
        for video in catalog.videos:
            if video.course_id not in scopes or video.video_id in seen:
                continue
            seen.add(video.video_id)
            events.append(
                VideoAvailable(
                    event_id=f"video:{student_id}:{video.video_id}",
                    student_id=student_id,
                    course_id=video.course_id,
                    video_id=video.video_id,
                )
            )
        return events

    def _progress(
        self,
        student_id: str,
        courses: tuple[str, ...],
    ) -> list[AnalyticsEvent]:
        """生成已购课程范围内的视频完成事件。

        观看进度目前只有本地 `student_video_progress` 一张表记录（由后续的播放
        上报写入）；上游课程目录接口只返回目录，不返回进度。
        """
        if not courses:
            return []
        rows = self.db.execute(
            select(
                StudentVideoProgress.id,
                Video.id,
                StudentVideoProgress.completed_at,
            )
            .select_from(Video)
            .join(
                StudentVideoProgress,
                StudentVideoProgress.video_id == Video.id,
            )
            .where(
                StudentVideoProgress.student_id == student_id,
                Video.course_id.in_(courses),
                StudentVideoProgress.completed_at.is_not(None),
            )
            .order_by(StudentVideoProgress.completed_at, StudentVideoProgress.id)
        )
        return [
            VideoCompleted(
                event_id=f"progress:{progress_id}",
                student_id=student_id,
                video_id=video_id,
                completed_at=completed_at,
            )
            for progress_id, video_id, completed_at in rows
        ]

    def _cached_videos(
        self,
        student_id: str,
        courses: tuple[str, ...],
    ) -> list[AnalyticsEvent]:
        """本地缓存课件目录与完成事件，仅在无法读取上游时使用。"""
        events: list[AnalyticsEvent] = []
        rows = self.db.execute(
            select(Video.id, Video.course_id)
            .where(Video.course_id.in_(courses))
            .order_by(Video.course_id, Video.id)
        )
        for video_id, course_id in rows:
            events.append(
                VideoAvailable(
                    event_id=f"video:{student_id}:{video_id}",
                    student_id=student_id,
                    course_id=course_id,
                    video_id=video_id,
                )
            )
        events.extend(self._progress(student_id, courses))
        return events

    def _answers(
        self,
        student_id: str,
        videos: Mapping[str, tuple[CatalogVideo, str]],
    ) -> list[AnalyticsEvent]:
        """只把已提交练习中的已判分结果转换为 AnswerGraded 事件。

        章节归属按「真实课件 > 本地视频缓存 > 练习会话」的顺序解析。练习会话
        一定记录了发起时的章节，所以即使课件目录缺少该视频，也不会丢归属。
        """
        rows = self.db.execute(
            select(
                PracticeAnswer.id,
                PracticeAnswer.practice_id,
                PracticeSession.session_type,
                PracticeQuestion.question_type,
                PracticeAnswer.is_correct,
                PracticeAnswer.score,
                PracticeAnswer.answered_at,
                Video.chapter_id,
                Video.title,
                Chapter.title,
                PracticeQuestion.content,
                PracticeQuestion.video_id,
                PracticeSession.chapter_id,
                PracticeSession.course_id,
                PracticeSession.course_title,
            )
            .join(
                PracticeSession,
                PracticeAnswer.practice_id == PracticeSession.id,
            )
            .join(
                PracticeQuestion,
                PracticeAnswer.question_id == PracticeQuestion.id,
            )
            .outerjoin(Video, PracticeQuestion.video_id == Video.id)
            .outerjoin(Chapter, Video.chapter_id == Chapter.id)
            .where(
                PracticeAnswer.student_id == student_id,
                PracticeSession.student_id == student_id,
                PracticeQuestion.practice_id == PracticeSession.id,
                PracticeSession.status == "submitted",
                PracticeSession.submitted_at.is_not(None),
            )
            .order_by(PracticeAnswer.answered_at, PracticeAnswer.id)
        )
        events: list[AnalyticsEvent] = []
        for (
            answer_id,
            practice_id,
            session_type,
            question_type,
            is_correct,
            score,
            answered_at,
            cached_chapter_id,
            cached_video_title,
            cached_chapter_title,
            content,
            video_id,
            session_chapter_id,
            session_course_id,
            session_course_title,
        ) in rows:
            entry = videos.get(video_id) if video_id else None
            video, course_title = entry if entry else (None, "")
            # 模块归属：看板按模块（课程）切换展示，所以每条作答都要能回答
            # 「属于哪门已购课程」。真实课件目录最权威，练习会话记录的课程
            # 作为兜底，两者都缺时置空并在前端归入未归属分组。
            course_id = (video.course_id if video else None) or session_course_id or ""
            course_title = course_title or session_course_title or ""
            # 按课件（知识点）聚合：上游整门课往往只有一个 chapterId，按章节聚合
            # 会把所有课件并成一块，趋势与薄弱点无法对应到具体内容。
            chapter_id = (
                (video.video_id if video else None)
                or video_id
                or cached_chapter_id
                or session_chapter_id
            )
            title = (
                (video.title if video else None)
                or (video.chapter_title if video else None)
                or cached_video_title
                or cached_chapter_title
            )
            # 多门课程经常出现同名课件（例如两门课都有「变量与数据类型」），
            # 只显示课件名会让趋势图例和薄弱点卡片出现两条一样的标签。
            # 有课程名时统一拼成「课程 · 课件」，缺失时退回原标题。
            chapter_title = (
                f"{course_title} · {title}" if course_title and title else title
            )
            events.append(
                AnswerGraded(
                    event_id=f"answer:{answer_id}",
                    student_id=student_id,
                    practice_id=practice_id,
                    answer_id=answer_id,
                    session_type=session_type,
                    question_type=question_type,
                    is_correct=bool(is_correct),
                    score=float(score),
                    answered_at=answered_at,
                    chapter_id=chapter_id,
                    chapter_title=chapter_title,
                    question_text=_stem(content),
                    course_id=course_id,
                    course_title=course_title,
                )
            )
        return events


def _video_index(catalog: CourseCatalog) -> dict[str, tuple[CatalogVideo, str]]:
    """按 videoId 索引真实课件，并带上课程名用于区分同名课件。"""
    titles = {course.course_id: course.title for course in catalog.courses}
    return {
        video.video_id: (video, titles.get(video.course_id, ""))
        for video in catalog.videos
    }


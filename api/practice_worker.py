"""练习专用后台进程。启动：python -m api.practice_worker。"""

from time import sleep

from api.contracts.practice import PracticeStartResponse, PracticeSubmitResponse
from contexts.exam_grading.infrastructure.adapter import GradingAdapter
from contexts.exam_paper_generation.domain.material import clean
from contexts.exam_paper_generation.infrastructure.adapter import QuestionGenerationAdapter
from contexts.exam_paper_generation.infrastructure.reviewer import QuestionReviewer
from contexts.self_practice.application.service import PracticeService
from contexts.self_practice.infrastructure.checkpoint_model import CheckpointModel
from contexts.self_practice.infrastructure.repository import PracticeRepository
from contexts.self_practice.infrastructure.task_store import PracticeTasks, TaskLeaseLost
from shared.common.exception.base import AppException, ConflictException
from shared.common.util.id_util import new_practice_id
from shared.infrastructure.config import get_settings
from shared.infrastructure.db.session import get_session_factory
from shared.infrastructure.llm.factory import get_llm
from shared.infrastructure.observability.logging import configure_logging, get_logger

logger = get_logger(__name__)


def _submit(service: PracticeService, student: str, payload: dict) -> dict:
    practice_id = payload["practice_id"]
    answers = payload["answers"]
    try:
        return service.submit(student, practice_id, answers)
    except ConflictException:
        # 工作进程可能在成绩落库之后、标记任务完成之前退出；读回同一份答卷即可。
        detail = service.detail(student, practice_id)
        supplied = {item["question_id"]: item["answer"] for item in answers}
        saved = detail["answers"]
        if (
            detail["status"] != "submitted"
            or any(supplied.get(item["question_id"]) != item["answer"] for item in saved)
            or not supplied.keys() <= {item["question_id"] for item in saved}
        ):
            raise
        return {
            "practice_id": practice_id,
            "total_score": detail["total_score"],
            "full_score": detail["full_score"],
            "question_count": len(saved),
            "correct_count": sum(item["is_correct"] for item in saved),
            "results": saved,
        }


def execute(tasks: PracticeTasks, task: dict, llm, *, review: bool) -> None:
    checkpoint_model = CheckpointModel(llm, tasks, task)
    try:
        if task["claims"] > 5:
            tasks.finish(task, error={"code": 50000, "message": "任务多次中断，请重新发起"})
            return
        with tasks.factory() as session:
            repo = PracticeRepository(
                session, guard=lambda transaction: tasks.guard(transaction, task),
                on_reserve=lambda transaction, practice_id: tasks.bind_reservation(
                    transaction, task, practice_id
                ),
            )
            review_adapter = QuestionReviewer(checkpoint_model) if review else None
            service = PracticeService(
                repo,
                QuestionGenerationAdapter(checkpoint_model, reviewer=review_adapter),
                GradingAdapter(checkpoint_model),
                clean,
            )
            if task["operation"] == "generate":
                binding = tasks.checkpoint(task, tasks.RESERVATION_STEP)
                data = service.generate_prepared(
                    task["payload"], practice_id=binding["practice_id"] if binding else new_practice_id(),
                    shared_task=True, resume_reservation=binding is not None,
                )
                result = PracticeStartResponse.model_validate(data).model_dump(mode="json", by_alias=True)
                for question in result["questions"]:
                    question["referenceAnswer"] = {}
            else:
                data = _submit(service, task["student_id"], task["payload"])
                result = PracticeSubmitResponse.model_validate(data).model_dump(mode="json", by_alias=True)
        tasks.finish(task, result=result)
    except TaskLeaseLost:
        logger.info("practice_task_lease_lost", task_id=task["id"])
    except AppException as error:
        tasks.finish(task, error={"code": error.code, "message": error.message})


def main() -> None:
    configure_logging()
    settings = get_settings()
    # 单次调用可能因超时重试多次；租约必须覆盖最坏情况，避免重试期间被接管。
    tasks = PracticeTasks(
        get_session_factory(),
        lease_seconds=max(120, int(settings.llm_timeout) * (settings.llm_max_retries + 1) + 30),
    )
    llm = get_llm()
    logger.info("practice_worker_started", lease_seconds=int(tasks.lease_duration.total_seconds()))
    while True:
        try:
            task = tasks.claim()
            if task is not None:
                execute(tasks, task, llm, review=settings.llm_provider == "deepseek")
                continue
        except Exception as error:
            # 短暂的数据库或进程故障保留检查点；租约到期后由健康工作进程接手。
            logger.error("practice_worker_failed", error_type=type(error).__name__)
        sleep(1)


if __name__ == "__main__":
    main()

"""teaching_assistant 命令行入口：一条命令看到答案、溯源与落库结果。

默认使用 PDF 向量索引（`docs/vector_index`）；索引不存在时自动回退关键词检索：

    python -m contexts.teaching_assistant.cli --question "什么是知识图谱？" --dry-run

- `--dry-run`：不连 MySQL，只打印答疑结果；
- 不加 `--dry-run`：写入 `teaching_messages`；
- 默认 `LLM_PROVIDER=fake`：使用离线演示 FakeLLM，不调用真实大模型；
- 设置 `LLM_PROVIDER=deepseek` + `DEEPSEEK_API_KEY` 后走真实模型。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from contexts.teaching_assistant.application.ask import AnswerQuestionUseCase
from contexts.teaching_assistant.domain.constants import (
    COLLECTION_NAME,
    DEFAULT_SCORE_THRESHOLD,
    DEFAULT_TOP_K,
    VECTOR_COLLECTION_NAME,
    VECTOR_SCORE_THRESHOLD,
)
from contexts.teaching_assistant.domain.models import (
    AnswerResult,
    ConversationMessage,
    ConversationSummary,
)
from contexts.teaching_assistant.infrastructure.pdf_ingest import DEFAULT_INDEX_DIR
from contexts.teaching_assistant.infrastructure.repository import SqlAlchemyConversationRepository
from contexts.teaching_assistant.infrastructure.vector_retrieval import get_vector_retrieval
from shared.common.exception.base import AppException
from shared.infrastructure.config import Settings, get_settings
from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.llm.port import LLMPort
from shared.infrastructure.retrieval.local_impl import LocalRetrievalImpl


class InMemoryConversationRepository:
    """dry-run 用内存仓库，不依赖 MySQL。"""

    def __init__(self) -> None:
        self.messages: list[ConversationMessage] = []

    def save_messages(self, messages: list[ConversationMessage]) -> None:
        self.messages.extend(messages)

    def list_messages(
        self,
        *,
        conversation_id: str,
        student_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationMessage], int]:
        rows = [
            message
            for message in self.messages
            if message.conversation_id == conversation_id and message.user_id == student_id
        ]
        return rows[(page - 1) * page_size : page * page_size], len(rows)

    def list_recent_messages(
        self,
        *,
        conversation_id: str,
        student_id: str,
        limit: int = 6,
    ) -> list[ConversationMessage]:
        rows = [
            message
            for message in self.messages
            if message.conversation_id == conversation_id and message.user_id == student_id
        ]
        return rows[-max(1, limit) :]

    def list_conversations(
        self,
        *,
        student_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationSummary], int]:
        grouped: dict[str, list[ConversationMessage]] = {}
        for message in self.messages:
            if message.user_id == student_id:
                grouped.setdefault(message.conversation_id, []).append(message)
        summaries = [
            ConversationSummary(
                conversation_id=conversation_id,
                student_id=student_id,
                message_count=len(messages),
                started_at=messages[0].created_at,
                last_message_at=messages[-1].created_at,
            )
            for conversation_id, messages in grouped.items()
        ]
        return summaries[(page - 1) * page_size : page * page_size], len(summaries)


def _demo_fake_llm() -> LLMPort:
    """离线演示用 FakeLLM：返回固定 JSON，不访问网络。"""
    response = json.dumps(
        {
            "answer": "（FakeLLM 演示）已根据检索到的课件片段生成回答；"
            "配置 DEEPSEEK_API_KEY 可切换真实模型。",
            "cited": [1],
        },
        ensure_ascii=False,
    )
    return FakeLLMAdapter(responses=[response])


def _resolve_llm(args: argparse.Namespace, settings: Settings) -> tuple[LLMPort, str]:
    """按 provider 选择真实 LLM 或离线 FakeLLM。"""
    if args.provider == "fake" or (args.provider is None and settings.llm_provider == "fake"):
        return _demo_fake_llm(), "fake（离线演示，未调用真实 LLM）"

    from shared.infrastructure.llm.factory import get_llm

    provider = args.provider or settings.llm_provider
    return get_llm(settings, provider=provider), provider


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="teaching_assistant 答疑命令行")
    parser.add_argument("--question", required=True, help="学员问题")
    parser.add_argument("--student-id", default="stu_demo", help="学员 ID")
    parser.add_argument("--conversation-id", default="conv_demo", help="会话 ID")
    parser.add_argument("--chunks-file", default="data/chunks.jsonl", help="关键词切块 JSONL")
    parser.add_argument(
        "--retrieval",
        choices=["vector", "local"],
        default="vector",
        help="检索方式：vector=PDF 向量索引，local=关键词检索",
    )
    parser.add_argument("--collection", default=None, help="检索集合；缺省按 retrieval 选择")
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, help="召回条数")
    parser.add_argument(
        "--threshold",
        type=float,
        default=None,
        help=f"置信度阈值；缺省 vector={VECTOR_SCORE_THRESHOLD} / local={DEFAULT_SCORE_THRESHOLD}",
    )
    parser.add_argument(
        "--provider",
        choices=["fake", "deepseek"],
        default=None,
        help="LLM provider；缺省读 LLM_PROVIDER",
    )
    parser.add_argument("--database-url", default=None, help="覆盖 DATABASE_URL（非 dry-run）")
    parser.add_argument("--dry-run", action="store_true", help="不写 MySQL，只打印结果")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    return parser


def _print_human(
    *,
    question: str,
    provider_label: str,
    retrieval_label: str,
    result: AnswerResult,
    conversation_id: str,
    student_id: str,
    dry_run: bool,
    message_count: int,
) -> None:
    print("=" * 72)
    print(f"问题：{question}")
    print(f"是否回答：{result.answered}")
    print(f"答案：{result.answer}")
    print("溯源：")
    if result.sources:
        for index, source in enumerate(result.sources, 1):
            text = source.text.replace("\n", " ")
            suffix = "..." if len(text) > 180 else ""
            print(
                f"  [{index}] {source.chapter_id} | {source.title} | "
                f"{source.heading_path} | score={source.score}"
            )
            print(f"      原文：{text[:180]}{suffix}")
    else:
        print("  （无）")
    print(f"LLM：{provider_label}")
    print(f"检索：{retrieval_label}")
    print(f"会话：conversationId={conversation_id}, studentId={student_id}")
    print(f"落库：{'dry-run，未写 MySQL' if dry_run else f'{message_count} 条'}")
    print("=" * 72)


def main(argv: list[str] | None = None) -> int:
    """命令行入口。"""
    args = _build_parser().parse_args(argv)
    settings = get_settings()

    if args.retrieval == "vector":
        if not (DEFAULT_INDEX_DIR / "manifest.json").exists():
            print(
                f"[提示] 未找到向量索引 {DEFAULT_INDEX_DIR}：本次答疑会直接返回固定兜底话术"
                "（不会改用其他课程的语料）；可先运行 pdf_ingest 构建索引。",
                file=sys.stderr,
            )
        retrieval = get_vector_retrieval()
        collection = args.collection or VECTOR_COLLECTION_NAME
        threshold = args.threshold if args.threshold is not None else VECTOR_SCORE_THRESHOLD
        retrieval_label = "vector（PDF 向量索引）"
    else:
        if not Path(args.chunks_file).exists():
            print(
                f"[提示] 未找到 {args.chunks_file}，将回退到 data/docs/*.md；"
                "可先运行 build_chunks 提高召回质量。",
                file=sys.stderr,
            )
        retrieval = LocalRetrievalImpl(chunks_file=args.chunks_file)
        collection = args.collection or COLLECTION_NAME
        threshold = args.threshold if args.threshold is not None else DEFAULT_SCORE_THRESHOLD
        retrieval_label = "local（关键词检索）"

    session = None
    try:
        llm, provider_label = _resolve_llm(args, settings)
        if args.dry_run:
            repository: Any = InMemoryConversationRepository()
        else:
            from shared.infrastructure.db.session import get_session_factory

            session = get_session_factory(args.database_url)()
            repository = SqlAlchemyConversationRepository(session)

        use_case = AnswerQuestionUseCase(
            llm=llm,
            retrieval=retrieval,
            repository=repository,
            collection=collection,
            top_k=args.top_k,
            threshold=threshold,
        )
        with contextlib.redirect_stdout(sys.stderr):
            result = use_case.execute(
                conversation_id=args.conversation_id,
                student_id=args.student_id,
                question=args.question,
            )
        messages, total = repository.list_messages(
            conversation_id=args.conversation_id,
            student_id=args.student_id,
        )
        if args.json:
            payload = {
                "question": args.question,
                "provider": provider_label,
                "retrieval": retrieval_label,
                "dryRun": args.dry_run,
                "result": result.model_dump(),
                "persistedMessageCount": total,
                "messages": [message.model_dump(mode="json") for message in messages],
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            _print_human(
                question=args.question,
                provider_label=provider_label,
                retrieval_label=retrieval_label,
                result=result,
                conversation_id=args.conversation_id,
                student_id=args.student_id,
                dry_run=args.dry_run,
                message_count=total,
            )
        return 0
    except AppException as exc:
        print(f"[业务错误] code={exc.code} message={exc.message}")
        return 1
    except SQLAlchemyError as exc:
        print(f"[数据库错误] {exc}")
        print("提示：可先加 --dry-run 验证答疑链路；或设置 --database-url 指向可用 MySQL。")
        return 1
    finally:
        if session is not None:
            session.close()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

"""练习工作进程的 LangGraph 同步 Checkpointer。一个任务只运行一个根图。"""

from base64 import b64decode, b64encode
from collections.abc import Iterator, Sequence
from typing import Any
from zlib import compress, decompress

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from sqlalchemy import delete, insert, select, update

from contexts.self_practice.infrastructure.task_schema import checkpoints
from contexts.self_practice.infrastructure.task_store import PracticeTasks


class PracticeGraphSaver(BaseCheckpointSaver[int]):
    """只保存图状态、父版本及节点写入。任务结束时由队列与任务结果一并清理。"""

    def __init__(self, queue: PracticeTasks, task: dict):
        super().__init__(serde=JsonPlusSerializer(allowed_msgpack_modules=[]))
        self.queue = queue
        self.task = task
        kind = "grading"
        if task["operation"] == "generate":
            kind = {"practice": "generation", "chapter_exam": "exam"}[task["payload"]["mode"]]
        self.thread_id = f"{kind}:{task['id']}"
        self.prefix = f"lg:{kind}:"
        self.staging = f"pw:{kind}:"

    def _check(self, config: RunnableConfig) -> None:
        settings = config["configurable"]
        if settings["thread_id"] != self.thread_id or settings.get("checkpoint_ns"):
            raise ValueError("检查点不属于当前任务的根图")

    def _config(self, checkpoint_id: str) -> RunnableConfig:
        return {
            "configurable": {"thread_id": self.thread_id, "checkpoint_ns": "", "checkpoint_id": checkpoint_id}
        }

    def _pack(self, value: Any) -> list[str]:
        # 保留通道整数键和集合类型。重复的教材、题面先压缩，再写入 JSON 列。
        tag, data = self.serde.dumps_typed(value)
        return [tag, b64encode(compress(data)).decode("ascii")]

    def _unpack(self, value: list[str]) -> Any:
        tag, data = value
        return self.serde.loads_typed((tag, decompress(b64decode(data))))

    def _read(self, value: dict) -> CheckpointTuple:
        checkpoint = self._unpack(value["checkpoint"])
        parent = value["parent"]
        # 顺序与 LangGraph 的 task_path、task_id、写入序号一致。
        writes = sorted(value["writes"].values(), key=lambda w: w[:3])
        return CheckpointTuple(
            config=self._config(checkpoint["id"]),
            checkpoint=checkpoint,
            metadata=value["metadata"],
            parent_config=self._config(parent) if parent else None,
            pending_writes=[(node, channel, self._unpack(data)) for _, node, _, channel, data in writes],
        )

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return next(self.list(config, limit=1), None)

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        key = checkpoints.c.step_key
        query = (
            select(checkpoints.c.value)
            .where(checkpoints.c.task_id == self.task["id"], key.startswith(self.prefix))
            .order_by(key.desc())
        )
        if config is not None:
            self._check(config)
            if checkpoint_id := get_checkpoint_id(config):
                query = query.where(key == self.prefix + checkpoint_id)
        if before:
            self._check(before)
            query = query.where(key < self.prefix + before["configurable"]["checkpoint_id"])
        if limit is not None and not filter:
            query = query.limit(limit)
        with self.queue.leased_session(self.task) as session:
            values = session.scalars(query).all()
        for value in values:
            if limit == 0:
                break
            if filter and any(value["metadata"].get(k) != v for k, v in filter.items()):
                continue
            yield self._read(value)
            if limit is not None:
                limit -= 1

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        self._check(config)
        value = {
            "checkpoint": self._pack(checkpoint),
            "parent": get_checkpoint_id(config),
            "metadata": get_checkpoint_metadata(config, metadata),
            "writes": {},
        }
        # LangGraph 可在另一线程先提交 put_writes。暂存行不参与 list/get_tuple。
        with self.queue.leased_session(self.task) as session:
            staged = (
                checkpoints.c.task_id == self.task["id"],
                checkpoints.c.step_key == self.staging + checkpoint["id"],
            )
            pending = session.scalar(select(checkpoints.c.value).where(*staged))
            key = self.prefix + checkpoint["id"]
            if pending is not None:
                value["writes"] = pending["writes"]
                session.execute(update(checkpoints).where(*staged).values(step_key=key, value=value))
            else:
                session.execute(
                    insert(checkpoints).values(task_id=self.task["id"], step_key=key, value=value)
                )
        return self._config(checkpoint["id"])

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        self._check(config)
        key = (
            checkpoints.c.task_id == self.task["id"],
            checkpoints.c.step_key == self.prefix + config["configurable"]["checkpoint_id"],
        )
        # 外层任务行锁串行化并发批次。task_id 在此是 LangGraph 的节点任务标识。
        with self.queue.leased_session(self.task) as session:
            value = session.scalar(select(checkpoints.c.value).where(*key))
            if value is None:
                step = self.staging + config["configurable"]["checkpoint_id"]
                key = (checkpoints.c.task_id == self.task["id"], checkpoints.c.step_key == step)
                value = session.scalar(select(checkpoints.c.value).where(*key))
                if value is None:
                    value = {"writes": {}}
                    session.execute(
                        insert(checkpoints).values(task_id=self.task["id"], step_key=step, value=value)
                    )
            pending = value["writes"]
            for index, (channel, result) in enumerate(writes):
                position = WRITES_IDX_MAP.get(channel, index)
                slot = f"{task_id}:{position}"
                if position < 0 or slot not in pending:
                    pending[slot] = [task_path, task_id, position, channel, self._pack(result)]
            session.execute(update(checkpoints).where(*key).values(value=value))

    def delete_thread(self, thread_id: str) -> None:
        self._check({"configurable": {"thread_id": thread_id}})
        with self.queue.leased_session(self.task) as session:
            session.execute(
                delete(checkpoints).where(
                    checkpoints.c.task_id == self.task["id"],
                    (
                        checkpoints.c.step_key.startswith(self.prefix)
                        | checkpoints.c.step_key.startswith(self.staging)
                    ),
                )
            )

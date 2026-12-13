"""隔离对照：相同的三步固定模型输出，核题响应已返回后注入中断。"""
import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, sleep
from typing import TypedDict
from uuid import uuid4

from dotenv import dotenv_values
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from sqlalchemy import delete, update
from sqlalchemy.engine import make_url

from contexts.self_practice.infrastructure.checkpoint_model import CheckpointModel
from contexts.self_practice.infrastructure.task_schema import tasks
from contexts.self_practice.infrastructure.task_store import PracticeTasks
from contexts.self_practice.local_demo import LOCAL_DB
from shared.infrastructure.db.session import get_session_factory
from shared.infrastructure.llm.port import LLMResult


class Interrupted(Exception):
    pass


class State(TypedDict, total=False):
    draft: str
    verdict: str
    paper: str


class Model:
    def __init__(self):
        self.calls = []

    def chat(self, messages, **options):
        step = messages[0]["content"]
        self.calls.append(step)
        sleep(0.02)
        return LLMResult(content={"generate": "q1,q2", "review": "reject q2", "repair": "q1,q3"}[step])


def call(model, step):
    return model.chat([{"role": "user", "content": step}]).content


def run_mysql(factory, interrupt):
    queue = PracticeTasks(factory)
    identifier = str(uuid4())
    queue.enqueue(identifier, "benchmark", "benchmark", {}, {})
    model = Model()
    try:
        started = perf_counter()
        task = queue.claim()
        assert task["id"] == identifier, "实验需要没有其他任务等待的隔离库"
        try:
            checkpoint = CheckpointModel(model, queue, task)
            call(checkpoint, "generate")
            call(checkpoint, "review")
            if interrupt:
                raise Interrupted
        except Interrupted:
            with factory.begin() as db:
                db.execute(
                    update(tasks)
                    .where(tasks.c.id == identifier)
                    .values(lease_until=datetime(2000, 1, 1))
                )
            task = queue.claim()
            assert task["id"] == identifier
            checkpoint = CheckpointModel(model, queue, task)
            call(checkpoint, "generate")
            call(checkpoint, "review")
        paper = call(checkpoint, "repair")
        queue.finish(task, result={"paper": paper})
        return model.calls, paper, round((perf_counter() - started) * 1000, 1)
    finally:
        with factory.begin() as db:
            db.execute(delete(tasks).where(tasks.c.id == identifier))


def run_graph(path, interrupt):
    model = Model()
    fault = interrupt

    def repair(state):
        nonlocal fault
        assert state["verdict"] == "reject q2"
        if fault:
            fault = False
            raise Interrupted
        return {"paper": call(model, "repair")}

    def compile_graph(saver):
        graph = StateGraph(State)
        graph.add_node("generate", lambda _: {"draft": call(model, "generate")})
        graph.add_node("review", lambda _: {"verdict": call(model, "review")})
        graph.add_node("repair", repair)
        graph.add_edge(START, "generate")
        graph.add_edge("generate", "review")
        graph.add_edge("review", "repair")
        graph.add_edge("repair", END)
        return graph.compile(checkpointer=saver)

    config = {"configurable": {"thread_id": str(uuid4())}}
    started = perf_counter()
    try:
        with SqliteSaver.from_conn_string(str(path)) as saver:
            result = compile_graph(saver).invoke({}, config, durability="sync")
    except Interrupted:
        with SqliteSaver.from_conn_string(str(path)) as saver:
            result = compile_graph(saver).invoke(None, config, durability="sync")
    return model.calls, result["paper"], round((perf_counter() - started) * 1000, 1)


url = dotenv_values(LOCAL_DB)["DATABASE_URL"]
db = make_url(url)
assert (db.host, db.port, db.database) == ("127.0.0.1", 3307, "mbz_practice_test")
factory = get_session_factory(url)
with TemporaryDirectory() as directory:
    path = Path(directory) / "graph.db"
    for interrupt in (False, True):
        for name, run in (
            ("python_mysql", lambda interrupt=interrupt: run_mysql(factory, interrupt)),
            ("langgraph_sqlite", lambda interrupt=interrupt: run_graph(path, interrupt)),
        ):
            calls, paper, milliseconds = run()
            assert paper == "q1,q3" and calls == ["generate", "review", "repair"]
            print(
                json.dumps(
                    dict(engine=name, interrupted=interrupt, calls=calls, ms=milliseconds)
                ),
                flush=True,
            )

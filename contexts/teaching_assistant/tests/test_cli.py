"""命令行冒烟测试：不连 MySQL，直接看答案与溯源。"""

from __future__ import annotations

import json
from pathlib import Path

from contexts.teaching_assistant.cli import main
from contexts.teaching_assistant.domain.constants import FALLBACK_ANSWER


def _write_chunks(path: Path, *, text: str, chapter_id: str = "cha_1") -> None:
    record = {
        "text": text,
        "score": 0.9,
        "metadata": {
            "chapterId": chapter_id,
            "title": "并发",
            "headingPath": "第2章 > goroutine",
        },
    }
    path.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")


def test_cli_dry_run_prints_human_readable_result(tmp_path: Path, capsys):
    chunks = tmp_path / "chunks.jsonl"
    _write_chunks(chunks, text="goroutine 是轻量级并发单元。")
    code = main(
        [
            "--question",
            "goroutine 是什么？",
            "--chunks-file",
            str(chunks),
            "--dry-run",
            "--retrieval",
            "local",
            "--provider",
            "fake",
            "--threshold",
            "0",
        ]
    )
    assert code == 0
    output = capsys.readouterr().out
    assert "是否回答：True" in output
    assert "cha_1" in output
    assert "FakeLLM" in output
    assert "dry-run，未写 MySQL" in output


def test_cli_json_output_contains_result_and_messages(tmp_path: Path, capsys):
    chunks = tmp_path / "chunks.jsonl"
    _write_chunks(chunks, text="goroutine 是轻量级并发单元。")
    code = main(
        [
            "--question",
            "goroutine 是什么？",
            "--chunks-file",
            str(chunks),
            "--dry-run",
            "--retrieval",
            "local",
            "--provider",
            "fake",
            "--threshold",
            "0",
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["result"]["answered"] is True
    assert payload["result"]["sources"][0]["chapter_id"] == "cha_1"
    assert payload["persistedMessageCount"] == 2
    assert [message["role"] for message in payload["messages"]] == ["user", "assistant"]


def test_cli_low_confidence_uses_fallback(tmp_path: Path, capsys):
    chunks = tmp_path / "chunks.jsonl"
    _write_chunks(chunks, text="量子计算是完全不同的内容。")
    code = main(
        [
            "--question",
            "goroutine 是什么？",
            "--chunks-file",
            str(chunks),
            "--dry-run",
            "--retrieval",
            "local",
            "--provider",
            "fake",
            "--threshold",
            "0.99",
        ]
    )
    assert code == 0
    output = capsys.readouterr().out
    assert "是否回答：False" in output
    assert FALLBACK_ANSWER in output
    assert "溯源：" in output
    assert "（无）" in output

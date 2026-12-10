"""切块 CLI 单测：产物可直接被 RetrievalPort 读取。"""

from __future__ import annotations

import json
from pathlib import Path

from contexts.teaching_assistant.infrastructure.build_chunks import main
from shared.infrastructure.retrieval.local_impl import LocalRetrievalImpl


def test_cli_writes_retrieval_compatible_jsonl(tmp_path: Path):
    source = tmp_path / "demo.md"
    source.write_text("# 课程\n\n## 并发\n\ngoroutine 是轻量级并发单元。\n", encoding="utf-8")
    output = tmp_path / "chunks.jsonl"
    code = main(
        [
            "--input",
            str(source),
            "--out",
            str(output),
            "--doc-id",
            "doc_test",
            "--chapter-id",
            "cha_test",
            "--title",
            "课程",
        ]
    )
    assert code == 0
    lines = output.read_text(encoding="utf-8").splitlines()
    assert lines
    first = json.loads(lines[0])
    assert first["docId"] == "doc_test"
    assert first["chapterId"] == "cha_test"
    assert first["metadata"]["chapterId"] == "cha_test"
    impl = LocalRetrievalImpl(chunks_file=str(output))
    results = impl.search("goroutine", top_k=3, collection="teaching_assistant_chunks")
    assert results
    assert results[0]["metadata"]["chapterId"] == "cha_test"


def test_cli_generates_doc_and_chapter_ids(tmp_path: Path):
    source = tmp_path / "faq.md"
    source.write_text("## 如何报名？\n\n联系课程顾问。\n", encoding="utf-8")
    output = tmp_path / "faq.jsonl"
    assert main(["--input", str(source), "--out", str(output)]) == 0
    first = json.loads(output.read_text(encoding="utf-8").splitlines()[0])
    assert first["docId"].startswith("doc_")
    assert first["chapterId"].startswith("cha_")

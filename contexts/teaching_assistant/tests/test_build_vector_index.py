"""PDF 向量索引构建测试（fake embedder，不下载模型）。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pymupdf

from contexts.teaching_assistant.infrastructure.pdf_ingest import build_index


def test_build_index_writes_chunks_and_embeddings(tmp_path: Path):
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    pdf_path = pdf_dir / "demo.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "goroutine is a lightweight concurrency unit")
    document.save(pdf_path)
    document.close()

    def fake_embedder(texts: list[str]) -> np.ndarray:
        return np.ones((len(texts), 4), dtype=np.float32)

    index_dir = tmp_path / "index"
    manifest = build_index(
        pdf_dir=pdf_dir,
        out_dir=index_dir,
        model_name="fake",
        embedder=fake_embedder,
    )

    assert manifest["pdf_count"] == 1
    assert manifest["page_count"] == 1
    assert manifest["chunk_count"] >= 1
    assert manifest["dim"] == 4
    assert (index_dir / "manifest.json").exists()
    assert (index_dir / "chunks.jsonl").exists()
    assert (index_dir / "embeddings.npy").exists()

    chunks = [
        json.loads(line)
        for line in (index_dir / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert chunks
    assert chunks[0]["metadata"]["sourcePath"].endswith("demo.pdf")
    assert chunks[0]["row"] == 0

    embeddings = np.load(index_dir / "embeddings.npy")
    assert embeddings.shape == (manifest["chunk_count"], 4)

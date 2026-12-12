"""PDF 向量化入库：提取 -> 清洗 -> 切块 -> embedding -> 本地向量索引。

产物目录（默认 contexts/teaching_assistant/docs/vector_index）：
- chunks.jsonl：text + metadata + row
- embeddings.npy：float32 归一化向量矩阵
- manifest.json：模型、维度、切片/embedding 耗时与统计
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from contexts.teaching_assistant.domain.pdf_chunking import (
    PdfChunk,
    chunk_pdf_page,
    stable_id,
)

Embedder = Callable[[list[str]], np.ndarray]

DEFAULT_PDF_DIR = Path(__file__).resolve().parents[1] / "docs" / "pdfs"
DEFAULT_INDEX_DIR = Path(__file__).resolve().parents[1] / "docs" / "vector_index"
DEFAULT_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


def extract_pdf_pages(path: Path) -> tuple[list[dict[str, Any]], float]:
    """用 PyMuPDF 提取每页文本，返回 (pages, 耗时秒)。"""
    import pymupdf

    started = time.perf_counter()
    pages: list[dict[str, Any]] = []
    with pymupdf.open(path) as document:
        for page in document:
            pages.append({"page": page.number + 1, "text": page.get_text("text")})
    return pages, time.perf_counter() - started


def _load_embedder(model_name: str, batch_size: int) -> tuple[Embedder, int]:
    """加载本地 sentence-transformers 模型，返回编码函数与维度。"""
    from sentence_transformers import SentenceTransformer

    try:
        model = SentenceTransformer(model_name, device="cpu", local_files_only=True)
    except Exception as exc:  # noqa: BLE001 - 给 CLI 一个可读的失败原因
        raise RuntimeError(
            f"无法加载 embedding 模型 {model_name!r}。"
            "请确认模型已缓存到 HuggingFace cache，或传 --model 指向本地目录。"
        ) from exc

    dim_method = getattr(model, "get_embedding_dimension", None)
    dim = int(model.get_sentence_embedding_dimension()) if dim_method is None else int(dim_method())

    def encode(texts: list[str]) -> np.ndarray:
        vectors = model.encode(
            texts,
            batch_size=batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return np.asarray(vectors, dtype=np.float32)

    return encode, dim


def _source_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def build_index(
    *,
    pdf_dir: str | Path = DEFAULT_PDF_DIR,
    out_dir: str | Path = DEFAULT_INDEX_DIR,
    model_name: str = DEFAULT_MODEL,
    max_chars: int = 800,
    overlap: int = 80,
    batch_size: int = 32,
    embedder: Embedder | None = None,
) -> dict[str, Any]:
    """构建本地向量索引，返回 manifest。"""
    pdf_path = Path(pdf_dir)
    out_path = Path(out_dir)
    pdf_files = sorted(pdf_path.glob("*.pdf"))
    if not pdf_files:
        raise RuntimeError(f"{pdf_path} 下没有 PDF 文件")

    started_all = time.perf_counter()
    chunks: list[PdfChunk] = []
    pdf_metrics: list[dict[str, Any]] = []
    total_pages = 0
    total_chars = 0
    total_extract = 0.0
    total_chunk = 0.0

    for pdf_file in pdf_files:
        pages, extract_seconds = extract_pdf_pages(pdf_file)
        source_path = _source_path(pdf_file)
        doc_id = stable_id("doc", source_path)
        chapter_id = stable_id("cha", source_path)
        chunk_started = time.perf_counter()
        file_chunks: list[PdfChunk] = []
        file_chars = 0
        for page in pages:
            page_text = str(page["text"])
            file_chars += len(page_text)
            file_chunks.extend(
                chunk_pdf_page(
                    text=page_text,
                    page=int(page["page"]),
                    source_path=source_path,
                    title=pdf_file.stem,
                    doc_id=doc_id,
                    chapter_id=chapter_id,
                    max_chars=max_chars,
                    overlap=overlap,
                )
            )
        chunk_seconds = time.perf_counter() - chunk_started
        chunks.extend(file_chunks)
        total_pages += len(pages)
        total_chars += file_chars
        total_extract += extract_seconds
        total_chunk += chunk_seconds
        lengths = [len(chunk.text) for chunk in file_chunks] or [0]
        pdf_metrics.append(
            {
                "name": pdf_file.name,
                "pages": len(pages),
                "chars": file_chars,
                "chunks": len(file_chunks),
                "extract_seconds": round(extract_seconds, 3),
                "chunk_seconds": round(chunk_seconds, 3),
                "avg_chars": round(statistics.mean(lengths), 1),
                "max_chars": max(lengths),
            }
        )

    if not chunks:
        raise RuntimeError("PDF 中没有可切块的文本")

    texts = [chunk.text for chunk in chunks]
    if embedder is None:
        embedder, _ = _load_embedder(model_name, batch_size)
    embed_started = time.perf_counter()
    embeddings = np.asarray(embedder(texts), dtype=np.float32)
    embed_seconds = time.perf_counter() - embed_started
    if embeddings.ndim != 2 or embeddings.shape[0] != len(chunks):
        raise RuntimeError(
            f"embedding 形状不匹配：{embeddings.shape}，期望 ({len(chunks)}, dim)"
        )

    norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
    embeddings = embeddings / np.clip(norms, 1e-12, None)
    total_seconds = time.perf_counter() - started_all

    out_path.mkdir(parents=True, exist_ok=True)
    np.save(out_path / "embeddings.npy", embeddings)
    with (out_path / "chunks.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for row, chunk in enumerate(chunks):
            record = chunk.to_record()
            record["row"] = row
            handle.write(json.dumps(record, ensure_ascii=False))
            handle.write("\n")

    lengths = [len(chunk.text) for chunk in chunks]
    manifest: dict[str, Any] = {
        "model": model_name,
        "dim": int(embeddings.shape[1]),
        "count": len(chunks),
        "max_chars": max_chars,
        "overlap": overlap,
        "batch_size": batch_size,
        "pdf_count": len(pdf_files),
        "page_count": total_pages,
        "char_count": total_chars,
        "chunk_count": len(chunks),
        "total_extract_seconds": round(total_extract, 3),
        "total_chunk_seconds": round(total_chunk, 3),
        "total_embed_seconds": round(embed_seconds, 3),
        "total_seconds": round(total_seconds, 3),
        "embed_chunks_per_second": round(len(chunks) / embed_seconds, 1)
        if embed_seconds > 0
        else 0.0,
        "avg_chunk_chars": round(statistics.mean(lengths), 1),
        "median_chunk_chars": round(statistics.median(lengths), 1),
        "max_chunk_chars": max(lengths),
        "built_at": datetime.now(UTC).isoformat(),
        "pdfs": pdf_metrics,
    }
    (out_path / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return manifest


def _print_report(manifest: dict[str, Any], out_dir: Path) -> None:
    print(f"model: {manifest['model']}  dim={manifest['dim']}  chunks={manifest['count']}")
    print(f"index: {out_dir}")
    print("-" * 96)
    print(
        f"{'PDF':<32}{'Pages':>6}{'Chars':>9}{'Chunks':>7}"
        f"{'Extract(s)':>12}{'Chunk(s)':>10}{'Avg':>7}{'Max':>6}"
    )
    print("-" * 96)
    for item in manifest["pdfs"]:
        print(
            f"{item['name'][:30]:<32}{item['pages']:>6}{item['chars']:>9}"
            f"{item['chunks']:>7}{item['extract_seconds']:>12.2f}"
            f"{item['chunk_seconds']:>10.2f}{item['avg_chars']:>7.1f}"
            f"{item['max_chars']:>6}"
        )
    print("-" * 96)
    print(
        f"TOTAL pages={manifest['page_count']} chars={manifest['char_count']} "
        f"chunks={manifest['chunk_count']} "
        f"extract={manifest['total_extract_seconds']:.2f}s "
        f"chunk={manifest['total_chunk_seconds']:.2f}s "
        f"embed={manifest['total_embed_seconds']:.2f}s "
        f"total={manifest['total_seconds']:.2f}s "
        f"embed_speed={manifest['embed_chunks_per_second']:.1f} chunks/s"
    )
    print(
        f"chunk chars: avg={manifest['avg_chunk_chars']} "
        f"median={manifest['median_chunk_chars']} max={manifest['max_chunk_chars']}"
    )


def main(argv: list[str] | None = None) -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="PDF 向量化切片与本地索引构建")
    parser.add_argument("--pdf-dir", default=str(DEFAULT_PDF_DIR), help="PDF 目录")
    parser.add_argument("--out-dir", default=str(DEFAULT_INDEX_DIR), help="索引输出目录")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="sentence-transformers 模型")
    parser.add_argument("--max-chars", type=int, default=800, help="单块最大字符数")
    parser.add_argument("--overlap", type=int, default=80, help="相邻块重叠字符数")
    parser.add_argument("--batch-size", type=int, default=32, help="embedding batch size")
    args = parser.parse_args(argv)

    try:
        manifest = build_index(
            pdf_dir=args.pdf_dir,
            out_dir=args.out_dir,
            model_name=args.model,
            max_chars=args.max_chars,
            overlap=args.overlap,
            batch_size=args.batch_size,
        )
    except RuntimeError as exc:
        print(f"[失败] {exc}")
        return 1

    _print_report(manifest, Path(args.out_dir))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

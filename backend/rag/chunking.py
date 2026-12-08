"""AST-aware Python + Markdown section chunking for RAG."""
from __future__ import annotations

import ast
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, List, Optional

from rag.module_tags import module_tag_for_path

REPO_ROOT = Path(__file__).resolve().parents[2]

PYTHON_ROOTS = (
    "backend/engine",
    "backend/models",
    "backend/products",
    "backend/api/v1",
    "research/earnings_term_structure",
)

MARKDOWN_GLOBS = (
    "docs/**/*.md",
    "research/**/README.md",
)


@dataclass(frozen=True)
class CodeChunk:
    source_path: str
    symbol_name: str
    module_tag: str
    raw_code: str
    start_line: int
    end_line: int
    docstring: str = ""

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.raw_code.encode("utf-8")).hexdigest()


def _rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT)).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def chunk_python_source(source: str, source_path: str) -> List[CodeChunk]:
    """Split Python into class / top-level function / method chunks."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    lines = source.splitlines()
    tag = module_tag_for_path(source_path)
    out: List[CodeChunk] = []

    def slice_node(node: ast.AST) -> str:
        start = getattr(node, "lineno", 1) or 1
        end = getattr(node, "end_lineno", start) or start
        return "\n".join(lines[start - 1 : end])

    def add(symbol: str, node: ast.AST, doc: Optional[str] = None) -> None:
        raw = slice_node(node).strip()
        if not raw or len(raw) < 40:
            return
        start = int(getattr(node, "lineno", 1) or 1)
        end = int(getattr(node, "end_lineno", start) or start)
        out.append(
            CodeChunk(
                source_path=source_path,
                symbol_name=symbol,
                module_tag=tag,
                raw_code=raw,
                start_line=start,
                end_line=end,
                docstring=(doc or "").strip(),
            )
        )

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            add(node.name, node, ast.get_docstring(node) or "")
        elif isinstance(node, ast.ClassDef):
            add(node.name, node, ast.get_docstring(node) or "")
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    add(f"{node.name}.{child.name}", child, ast.get_docstring(child) or "")
    return out


_MD_HEADER = re.compile(r"^(#{1,3})\s+(.+?)\s*$", re.MULTILINE)


def chunk_markdown_text(text: str, source_path: str) -> List[CodeChunk]:
    """Split Markdown by ATX headers (#–###)."""
    tag = module_tag_for_path(source_path)
    matches = list(_MD_HEADER.finditer(text))
    if not matches:
        body = text.strip()
        if len(body) < 40:
            return []
        return [
            CodeChunk(
                source_path=source_path,
                symbol_name="document",
                module_tag=tag,
                raw_code=body[:12000],
                start_line=1,
                end_line=body.count("\n") + 1,
            )
        ]
    out: List[CodeChunk] = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        section = text[start:end].strip()
        if len(section) < 40:
            continue
        title = m.group(2).strip()[:120]
        start_line = text[:start].count("\n") + 1
        end_line = text[:end].count("\n") + 1
        out.append(
            CodeChunk(
                source_path=source_path,
                symbol_name=title,
                module_tag=tag,
                raw_code=section[:12000],
                start_line=start_line,
                end_line=end_line,
            )
        )
    return out


def iter_source_files(root: Optional[Path] = None) -> Iterator[Path]:
    base = root or REPO_ROOT
    for rel in PYTHON_ROOTS:
        d = base / rel
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*.py")):
            if p.name.startswith("_") and p.name not in ("__init__.py",):
                # still index __init__ lightly; skip private helpers named _foo.py at leaf? keep all .py
                pass
            if any(part.startswith(".") for part in p.parts):
                continue
            yield p
    for pattern in MARKDOWN_GLOBS:
        for p in sorted(base.glob(pattern)):
            if p.is_file():
                yield p


def iter_source_chunks(
    root: Optional[Path] = None,
    path_filter: Optional[Iterable[str]] = None,
) -> Iterator[CodeChunk]:
    filters = [f.replace("\\", "/") for f in (path_filter or [])]
    for path in iter_source_files(root):
        rel = _rel(path)
        if filters and not any(f in rel for f in filters):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if path.suffix == ".py":
            yield from chunk_python_source(text, rel)
        else:
            yield from chunk_markdown_text(text, rel)

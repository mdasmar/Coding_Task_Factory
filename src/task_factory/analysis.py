"""Read and search the pinned Click source, tests, and documentation."""

import ast
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from task_factory.repository import SHA

Area = Literal["source", "test", "docs"]
MAX_FILE_BYTES = 512_000
MAX_EXCERPT_CHARS = 12_000
IDENTIFIER = re.compile(r"\b[A-Za-z_]\w*\b")


@dataclass(frozen=True)
class Symbol:
    name: str
    qualified_name: str
    kind: str
    signature: str
    decorators: tuple[str, ...]
    docstring: str | None
    start: int
    end: int


@dataclass(frozen=True)
class IndexedFile:
    path: str
    area: Area
    line_count: int
    symbols: tuple[Symbol, ...]
    headings: tuple[str, ...]


@dataclass(frozen=True)
class SearchHit:
    path: str
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class RepositorySummary:
    base_commit: str
    files: tuple[IndexedFile, ...]
    module_tests: dict[str, tuple[str, ...]]


def _area(path: str) -> Area | None:
    suffix = PurePosixPath(path).suffix
    if any(part.startswith(".") or part == "__pycache__" for part in path.split("/")):
        return None
    if path.startswith("src/click/") and suffix == ".py":
        return "source"
    if path.startswith("tests/") and suffix == ".py":
        return "test"
    if (path.startswith("docs/") or path in {"README.md", "CHANGES.md"}) and suffix in {
        ".md",
        ".rst",
    }:
        return "docs"
    return None


class _SymbolVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.symbols: list[Symbol] = []
        self.scope: list[str] = []

    def _visit_definition(
        self,
        node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
        kind: str,
        signature: str,
    ) -> None:
        self.scope.append(node.name)
        start = min(
            (decorator.lineno for decorator in node.decorator_list), default=node.lineno
        )
        self.symbols.append(
            Symbol(
                node.name,
                ".".join(self.scope),
                kind,
                signature,
                tuple(ast.unparse(decorator) for decorator in node.decorator_list),
                ast.get_docstring(node),
                start,
                node.end_lineno or start,
            )
        )
        self.generic_visit(node)
        self.scope.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        bases = ", ".join(ast.unparse(base) for base in [*node.bases, *node.keywords])
        self._visit_definition(node, "class", f"{node.name}({bases})")

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        is_async = isinstance(node, ast.AsyncFunctionDef)
        prefix = "async " if is_async else ""
        returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
        signature = f"{prefix}{node.name}({ast.unparse(node.args)}){returns}"
        self._visit_definition(
            node, "async function" if is_async else "function", signature
        )

    visit_AsyncFunctionDef = visit_FunctionDef


class RepositoryIndex:
    """Keep searchable content locally and return bounded excerpts on demand."""

    def __init__(self, repo: Path, commit: str) -> None:
        if not SHA.fullmatch(commit):
            raise ValueError("Expected a full commit SHA")
        command = ["git", "-C", str(repo)]
        listing = subprocess.check_output(
            [
                *command,
                "ls-tree",
                "-rlz",
                commit,
                "--",
                "src/click",
                "tests",
                "docs",
                "README.md",
                "CHANGES.md",
            ]
        )
        files = []
        self._lines: dict[str, list[str]] = {}
        test_words: dict[str, set[str]] = {}
        for record in listing.split(b"\0"):
            if not record:
                continue
            metadata, raw_path = record.split(b"\t", 1)
            mode, kind, object_id, size = metadata.split()
            path = raw_path.decode("utf-8", errors="surrogateescape")
            area = _area(path)
            if area is None or kind != b"blob" or mode not in {b"100644", b"100755"}:
                continue
            if int(size) > MAX_FILE_BYTES:
                continue
            content = subprocess.check_output(
                [*command, "cat-file", "blob", object_id.decode()]
            )
            if b"\0" in content:
                continue
            try:
                text = content.decode("utf-8")
            except UnicodeDecodeError:
                continue
            lines = text.splitlines()
            self._lines[path] = lines
            visitor = _SymbolVisitor()
            headings = ()
            if area == "docs":
                headings = tuple(
                    line.lstrip("# ") for line in lines if re.match(r"^#{1,6} ", line)
                )
            else:
                visitor.visit(ast.parse(text, filename=path))
                if area == "test":
                    test_words[path] = set(IDENTIFIER.findall(text))
            files.append(
                IndexedFile(path, area, len(lines), tuple(visitor.symbols), headings)
            )

        self.summary = RepositorySummary(
            commit, tuple(files), _associate_tests(files, test_words)
        )

    def read(self, path: str, start: int, end: int) -> SearchHit:
        """Return an inclusive, one-based range from an indexed path."""
        if path not in self._lines:
            raise ValueError("Path is outside the repository index")
        lines = self._lines[path]
        if not 1 <= start <= end <= len(lines) or end - start >= 200:
            raise ValueError("Expected a valid range of at most 200 lines")
        content = "\n".join(lines[start - 1 : end])
        if len(content) > MAX_EXCERPT_CHARS:
            raise ValueError("Excerpt exceeds the character limit")
        return SearchHit(path, start, end, content)

    def search_keywords(
        self, query: str, *, limit: int = 20, paths: set[str] | None = None
    ) -> list[SearchHit]:
        query = _search_query(query, limit)
        hits = []
        scope = (
            self._lines.keys() if paths is None else sorted(paths & self._lines.keys())
        )
        for path in scope:
            lines = self._lines[path]
            for number, line in enumerate(lines, 1):
                offset = line.casefold().find(query)
                if offset >= 0:
                    hits.append(
                        SearchHit(
                            path,
                            number,
                            number,
                            line[max(0, offset - 100) : offset + 300],
                        )
                    )
                    if len(hits) == limit:
                        return hits
        return hits

    def search_symbols(
        self, query: str, *, limit: int = 20
    ) -> list[tuple[str, Symbol]]:
        query = _search_query(query, limit)
        return [
            (file.path, symbol)
            for file in self.summary.files
            for symbol in file.symbols
            if query in symbol.qualified_name.casefold()
        ][:limit]


def _search_query(query: str, limit: int) -> str:
    query = query.strip()
    if not query or len(query) > 200 or not 1 <= limit <= 100:
        raise ValueError("Expected a query of 1–200 characters and a limit of 1–100")
    return query.casefold()


def _associate_tests(
    files: list[IndexedFile], test_words: dict[str, set[str]]
) -> dict[str, tuple[str, ...]]:
    associations = {}
    for file in files:
        if file.area != "source":
            continue
        module = PurePosixPath(file.path).stem
        names = {
            symbol.name
            for symbol in file.symbols
            if not symbol.name.startswith("_") and "." not in symbol.qualified_name
        }
        if module != "__init__":
            names.add(module)
        associations[file.path] = tuple(
            path
            for path, words in test_words.items()
            if names.intersection(words) or PurePosixPath(path).stem == f"test_{module}"
        )
    return associations

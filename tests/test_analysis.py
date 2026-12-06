from pathlib import Path

import pytest

from task_factory.analysis import RepositoryIndex
from task_factory.repository import git


@pytest.fixture
def index(tmp_path: Path) -> RepositoryIndex:
    git(tmp_path, "init", "-q")
    files = {
        "src/click/core.py": (
            "class Command:\n"
            "    @staticmethod\n"
            "    async def invoke(value: str = 'hi') -> str:\n"
            '        """A literal [token] example."""\n'
            "        return value\n"
        ),
        "tests/test_command.py": "from click.core import Command\n",
        "docs/commands.md": "# Commands\nHow to invoke a command.\n",
        "docs/binary.md": "a\x00b",
        "src/click/__pycache__/decoy.py": "def decoy(): pass\n",
        "other.py": "def decoy(): pass\n",
    }
    for name, content in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    (tmp_path / "docs/link.md").symlink_to("commands.md")
    git(tmp_path, "add", ".")
    git(
        tmp_path,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        "base",
    )
    commit = git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / "src/click/core.py").write_text("def uncommitted(): pass\n")
    return RepositoryIndex(tmp_path, commit)


def test_indexes_pinned_ast_docs_and_tests(index: RepositoryIndex) -> None:
    assert {file.path for file in index.summary.files} == {
        "src/click/core.py",
        "tests/test_command.py",
        "docs/commands.md",
    }
    path, symbol = index.search_symbols("command.invoke")[0]
    assert path == "src/click/core.py"
    assert symbol.signature == "async invoke(value: str='hi') -> str"
    assert symbol.docstring == "A literal [token] example."
    assert symbol.decorators == ("staticmethod",)
    assert symbol.start == 2
    assert index.summary.module_tests[path] == ("tests/test_command.py",)
    assert not index.search_symbols("uncommitted")


def test_search_is_literal_and_range_reads_are_scoped(index: RepositoryIndex) -> None:
    hit = index.search_keywords("[TOKEN]")[0]
    assert hit.start == 4
    assert "return value" in index.read(hit.path, 4, 5).text
    assert index.search_keywords(".*") == []
    assert len(index.search_keywords("command", limit=1)) == 1
    with pytest.raises(ValueError):
        index.search_keywords("")
    with pytest.raises(ValueError):
        index.read("../outside", 1, 1)
    with pytest.raises(ValueError):
        index.read("docs/link.md", 1, 1)
    with pytest.raises(ValueError):
        index.read(hit.path, 0, 5)

import subprocess
from pathlib import Path


def test_cli_smoke() -> None:
    result = subprocess.run(
        ["task-factory"],
        cwd=Path(__file__).parent,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout == "Task Factory initialized.\n"

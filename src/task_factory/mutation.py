"""Deterministic source mutations and Docker-only evaluation."""

import ast
import difflib
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import uuid4

from task_factory.execution_budget import DEADLINE, RunStop
from task_factory.factory_services import write_json
from task_factory.phase5_baseline import DockerBaselineRunner
from task_factory.phase6 import _worktree
from task_factory.repository import check_patch
from task_factory.solution_verification import verify_results


@dataclass(frozen=True)
class Mutant:
    path: str
    line: int
    operator: str
    before: str
    after: str
    start: int
    end: int


def mutants(path: str, baseline: str, source: str) -> list[Mutant]:
    old, lines = baseline.splitlines(), source.splitlines(keepends=True)
    changed = {
        line
        for tag, _, _, start, end in difflib.SequenceMatcher(
            a=old, b=source.splitlines(), autojunk=False
        ).get_opcodes()
        if tag != "equal"
        for line in range(start + 1, end + 1)
    }
    found = []
    tree = ast.parse(source)
    boolean_overrides: dict[ast.expr, str] = {}
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        positional = function.args.posonlyargs + function.args.args
        defaults = dict(
            zip(reversed(positional), reversed(function.args.defaults), strict=False)
        )
        defaults.update(
            zip(function.args.kwonlyargs, function.args.kw_defaults, strict=True)
        )
        for argument, default in defaults.items():
            if not isinstance(default, ast.Constant) or type(default.value) is not bool:
                continue
            boolean_overrides[default] = "flip_boolean_default"
            for keyword in ast.walk(function):
                if (
                    isinstance(keyword, ast.keyword)
                    and keyword.arg == argument.arg
                    and isinstance(keyword.value, ast.Name)
                    and keyword.value.id == argument.arg
                ):
                    boolean_overrides[keyword.value] = "ignore_boolean_override"
    for node in ast.walk(tree):
        if isinstance(node, ast.Return):
            target = node.value
            if target is None:
                continue
        elif isinstance(node, (ast.If, ast.While, ast.IfExp, ast.UnaryOp, ast.Compare)):
            target = node.test if isinstance(node, (ast.If, ast.While)) else node
        elif node in boolean_overrides:
            target = node
        else:
            continue
        if target.lineno not in changed or target.end_lineno != target.lineno:
            continue
        line = lines[target.lineno - 1]
        start = len(line.encode()[: target.col_offset].decode())
        end = len(line.encode()[: target.end_col_offset].decode())
        before = line[start:end]
        if node in boolean_overrides:
            operator = boolean_overrides[node]
            values = (
                ("False" if node.value else "True",)
                if isinstance(node, ast.Constant)
                else ("False", "True")
            )
            found.extend(
                Mutant(path, target.lineno, operator, before, value, start, end)
                for value in values
            )
            continue
        if isinstance(node, ast.Return):
            if (
                isinstance(target, ast.Call)
                and isinstance(target.func, ast.Name)
                and target.func.id == "len"
            ):
                for operator, after in (
                    ("increment_count", f"({before}) + 1"),
                    ("replace_count_with_zero", "0"),
                ):
                    found.append(
                        Mutant(path, target.lineno, operator, before, after, start, end)
                    )
                continue
            if not isinstance(target, ast.Constant) or type(target.value) is not int:
                continue
            operator, after = "increment_integer_result", str(target.value + 1)
        elif isinstance(node, ast.IfExp):
            operator, after = "ignore_override", ast.unparse(node.orelse)
        elif isinstance(node, ast.While):
            operator, after = "skip_loop", "False"
        elif isinstance(node, ast.If):
            operator, after = "invert_condition", f"not ({before})"
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            operator, after = "reverse_numeric_direction", before.removeprefix("-")
        elif (
            isinstance(node, ast.Compare)
            and len(node.ops) == 1
            and isinstance(node.ops[0], (ast.Lt, ast.LtE, ast.Gt, ast.GtE))
        ):
            operator = "change_boundary"
            node.ops[0] = {
                ast.Lt: ast.LtE,
                ast.LtE: ast.Lt,
                ast.Gt: ast.GtE,
                ast.GtE: ast.Gt,
            }[type(node.ops[0])]()
            after = ast.unparse(node)
        else:
            continue
        found.append(Mutant(path, target.lineno, operator, before, after, start, end))
    return sorted(
        set(found),
        key=lambda item: (
            item.operator != "reverse_numeric_direction",
            -item.line,
            item.operator,
            item.after,
        ),
    )


def apply_mutant(root: Path, mutant: Mutant, approved: set[str]) -> None:
    relative = Path(mutant.path)
    path = root / relative
    if (
        mutant.path not in approved
        or relative.is_absolute()
        or ".." in relative.parts
        or relative.parts[:2] != ("src", "click")
        or path.suffix != ".py"
        or path.resolve() != path
        or not path.is_file()
    ):
        raise ValueError("Unsafe mutation path")
    lines = path.read_text().splitlines(keepends=True)
    line = lines[mutant.line - 1]
    if (
        line[mutant.start : mutant.end] != mutant.before
        or mutant.before == mutant.after
    ):
        raise ValueError("Mutation does not match reference source")
    lines[mutant.line - 1] = line[: mutant.start] + mutant.after + line[mutant.end :]
    contents = "".join(lines)
    compile(contents, mutant.path, "exec")
    path.write_text(contents)


def classify(runs, inputs) -> tuple[str, dict]:
    result = verify_results(runs, inputs)
    if result["passed"]:
        return "survived", result
    if "environment" in result["categories"]:
        return "infrastructure_failure", result
    if runs["collection"].exit_code != 0 or any(
        run.exit_code == 2 for run in runs.values()
    ):
        return "invalid_mutation", result
    groups = result["results"]
    failures = [
        (
            group,
            runs["regression" if group == "regression" else "feature"].outcomes.get(
                node, []
            ),
        )
        for group, evidence in groups.items()
        for node in evidence["failed_ids"]
    ]
    if any(
        row.get("exception") in {"SyntaxError", "ImportError", "ModuleNotFoundError"}
        for _, records in failures
        for row in records
    ):
        return "invalid_mutation", result
    if not failures or any(
        not any(
            row["phase"] == "call"
            and row["outcome"] == "failed"
            and not row["xfail"]
            and (
                row.get("exception") == "AssertionError"
                or (
                    row.get("exception") == "Failed"
                    and row.get("message", "").startswith("DID NOT RAISE ")
                )
            )
            for row in records
        )
        for _, records in failures
    ):
        return "inconclusive", result
    return (
        "killed_by_feature"
        if any(group == "feature" for group, _ in failures)
        else "regression_only"
    ), result


def metrics(attempts: list[dict]) -> dict:
    statuses = (
        "killed_by_feature",
        "regression_only",
        "survived",
        "equivalent",
        "suspected_equivalent",
        "invalid_mutation",
        "infrastructure_failure",
        "inconclusive",
    )
    counts = {
        name: sum(item["status"] == name for item in attempts) for name in statuses
    }
    killed, regression, survived = (counts[key] for key in statuses[:3])
    denominator = killed + regression + survived
    return {
        **counts,
        "attempted": len(attempts),
        "valid_non_equivalent": denominator,
        "overall_detection_rate": (killed + regression) / denominator
        if denominator
        else None,
        "feature_detection_rate": killed / denominator if denominator else None,
    }


def run_mutations(
    manager,
    inputs,
    patch: bytes,
    changed: set[str],
    output: Path,
    limit: int,
    timeout: float,
    runner=None,
) -> dict:
    runner = runner or DockerBaselineRunner()
    commit = manager.read_pin().base_commit
    start = time.monotonic()
    deadline = DEADLINE.set((start + timeout, "mutation_time_budget"))
    attempts = []
    choices = []
    name = f"mutation-{uuid4().hex}"
    test = output / "test_feature.py"
    test.write_bytes(inputs.tests)
    stop = None
    try:
        with _worktree(manager, name + "-reference", commit) as tree:
            if not check_patch(tree, commit, patch):
                raise ValueError("Approved patch is not independently applicable")
            baseline = {
                path: (tree / path).read_text() if (tree / path).exists() else ""
                for path in sorted(changed)
                if path.startswith("src/click/") and path.endswith(".py")
            }
            subprocess.run(
                ["git", "-C", str(tree), "apply", "--index", "-"],
                input=patch,
                check=True,
            )
            for path, original in baseline.items():
                choices.extend(mutants(path, original, (tree / path).read_text()))
            ref = output / "reference"
            ref.mkdir()
            if not verify_results(runner.run_solution(tree, commit, test, ref), inputs)[
                "passed"
            ]:
                raise ValueError("Reference did not reproduce its approved outcomes")
        for number, mutant in enumerate(choices[:limit], 1):
            if time.monotonic() >= start + timeout:
                stop = "mutation_time_budget"
                break
            directory = output / f"mutant-{number}"
            directory.mkdir()
            row = {"mutation": asdict(mutant), "artifacts": str(directory)}
            attempts.append(row)
            try:
                with _worktree(manager, f"{name}-{number}", commit) as tree:
                    subprocess.run(
                        ["git", "-C", str(tree), "apply", "--index", "-"],
                        input=patch,
                        check=True,
                    )
                    apply_mutant(tree, mutant, changed)
                    row["status"], row["verification"] = classify(
                        runner.run_solution(tree, commit, test, directory), inputs
                    )
                    if row["status"] == "survived":
                        row["coverage_gap"] = (
                            "Review the approved criterion exercised by this changed expression"
                        )
            except (SyntaxError, ValueError, IndexError) as error:
                row.update(status="invalid_mutation", detail=str(error))
            except (OSError, subprocess.SubprocessError, RunStop) as error:
                row.update(status="infrastructure_failure", detail=type(error).__name__)
                if isinstance(error, RunStop) or time.monotonic() >= start + timeout:
                    stop = "mutation_time_budget"
                    break
            write_json(directory / "result.json", row)
    except (ValueError, OSError, subprocess.SubprocessError, RunStop) as error:
        stop = str(error)
    finally:
        DEADLINE.reset(deadline)
    return {
        "attempts": attempts,
        "metrics": metrics(attempts),
        "stop_reason": stop,
        "eligible_mutants": len(choices),
        "seconds": round(time.monotonic() - start, 3),
        "criterion_mapping": "Changed expressions are feature-local hypotheses; surviving cases require manual criterion mapping.",
    }

"""Counterfactual checks of unchanged behavior on the pinned baseline."""

import ast

from pydantic import BaseModel, ConfigDict, Field

from task_factory.feature_tests import GeneratedTests, QualityDefect
from task_factory.phase5_baseline import SuiteRun


class LegacyProbe(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    defect: QualityDefect
    keyword: str = Field(pattern=r"^[A-Za-z_]\w*$")
    paired: bool = False
    observations: tuple[str, ...] = Field(min_length=1, max_length=8)
    feature_text: str = Field(min_length=1, max_length=200)
    legacy_text: str = Field(min_length=1, max_length=200)

    def project(self, suite: GeneratedTests) -> str:
        """Omit one feature keyword and translate its expected value in one test."""
        tree = ast.parse(suite.python_code)
        tests = [
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
        ]
        target = next((node for node in tests if node.name == self.defect.test), None)
        if target is None:
            raise ValueError("Legacy probe target does not exist")
        calls = [
            (node, kw)
            for node in ast.walk(target)
            if isinstance(node, ast.Call)
            for kw in node.keywords
            if kw.arg == self.keyword
        ]
        if (
            len(calls) != 1
            or not isinstance(calls[0][1].value, ast.Constant)
            or calls[0][1].value.value != self.feature_text
        ):
            raise ValueError("Legacy probe requires one literal feature invocation")
        call, keyword = calls[0]
        call.keywords.remove(keyword)
        direct_bindings = {
            item.targets[0].id: item.value
            for item in target.body
            if isinstance(item, ast.Assign)
            and len(item.targets) == 1
            and isinstance(item.targets[0], ast.Name)
            and isinstance(item.value, ast.Constant)
            and sum(
                isinstance(node, ast.Name) and node.id == item.targets[0].id
                for node in ast.walk(target)
            )
            == 1
            + sum(
                isinstance(node, ast.Compare)
                and len(node.comparators) == 1
                and isinstance(node.comparators[0], ast.Name)
                and node.comparators[0].id == item.targets[0].id
                for node in ast.walk(target)
            )
        }
        expected_literals = {}
        for assertion in ast.walk(target):
            if not isinstance(assertion, ast.Assert) or not isinstance(
                assertion.test, ast.Compare
            ):
                continue
            for operand in assertion.test.comparators:
                if isinstance(operand, ast.Name):
                    operand = direct_bindings.get(operand.id)
                if isinstance(operand, ast.Constant) and isinstance(operand.value, str):
                    expected_literals[id(operand)] = operand
                elif (
                    self.paired
                    and isinstance(operand, ast.Call)
                    and isinstance(operand.func, ast.Attribute)
                    and operand.func.attr == "replace"
                    and len(operand.args) == 2
                    and isinstance(operand.args[1], ast.Constant)
                    and operand.args[1].value == self.feature_text + "\n"
                ):
                    expected_literals[id(operand.args[1])] = operand.args[1]
        replacements = 0
        for node in expected_literals.values():
            feature_line, legacy_line = (
                self.feature_text + "\n",
                self.legacy_text + "\n",
            )
            if node.value in {self.feature_text, feature_line}:
                node.value = (
                    self.legacy_text if node.value == self.feature_text else legacy_line
                )
                replacements += 1
            elif f"\n{feature_line}" in node.value:
                node.value = node.value.replace(f"\n{feature_line}", f"\n{legacy_line}")
                replacements += 1
        if not replacements:
            raise ValueError("Legacy probe did not find a matching expected value")
        tree.body = [node for node in tree.body if node not in tests or node is target]
        return ast.unparse(tree) + "\n"


def assertion_failures(
    run: SuiteRun, *, observation_lines: set[int] | None = None
) -> list[str]:
    """Require normal test execution; other failures cannot authorize repair."""
    failures = []
    if not run.selected or run.exit_code not in (0, 1):
        raise ValueError("Legacy probe did not execute normally")
    for node in run.selected:
        entries = run.outcomes.get(node, [])
        if [entry["phase"] for entry in entries] != ["setup", "call", "teardown"]:
            raise ValueError("Legacy probe did not complete every test phase")
        setup, call, teardown = entries
        if (
            setup["outcome"] != "passed"
            or teardown["outcome"] != "passed"
            or any(entry.get("xfail") for entry in entries)
        ):
            raise ValueError("Legacy probe encountered an unexpected test outcome")
        if call["outcome"] == "failed" and call.get("exception") == "AssertionError":
            if observation_lines is not None and (
                call.get("failure_line") not in observation_lines
                or call.get("failure_path", "").rsplit("/", 1)[-1] != "test_feature.py"
            ):
                raise ValueError("Legacy failure did not reach a declared observation")
            failures.append(node)
        elif call["outcome"] != "passed":
            raise ValueError("Legacy probe encountered a non-assertion failure")
    if bool(failures) != bool(run.exit_code):
        raise ValueError("Legacy probe exit status disagrees with test outcomes")
    return failures


def verify_assertion_scope(before: str, after: str, probe: LegacyProbe) -> None:
    """Allow only expected operands of existing equality assertions to change."""

    def function(tree: ast.Module) -> ast.FunctionDef:
        return next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == probe.defect.test
        )

    original = ast.parse(before)
    corrected = ast.parse(after)
    old, new = function(original), function(corrected)
    if probe.paired:
        if any(
            isinstance(node, ast.Name) and node.id == "_legacy"
            for node in ast.walk(old)
        ):
            raise ValueError("Paired recovery would shadow an existing binding")
        controls = [
            (index, statement)
            for index, statement in enumerate(old.body)
            if isinstance(statement, ast.Assign)
            and isinstance(statement.value, ast.Call)
            and any(kw.arg == probe.keyword for kw in statement.value.keywords)
        ]
        if len(controls) != 1:
            raise ValueError(
                "Paired repair requires a single assigned feature invocation"
            )
        index, statement = controls[0]
        invocation = statement.value
        invocation.keywords = [
            kw for kw in invocation.keywords if kw.arg != probe.keyword
        ]
        expected = ast.parse(f"_legacy = {ast.unparse(invocation)}").body[0]
        original = ast.parse(before)
        if index >= len(new.body) or ast.dump(new.body[index]) != ast.dump(expected):
            raise ValueError(
                "Paired repair must use the exact omitted-keyword invocation"
            )
        new.body.pop(index)

    def comparisons(node: ast.FunctionDef) -> list[ast.Compare]:
        return [
            item.test
            for item in ast.walk(node)
            if isinstance(item, ast.Assert)
            and isinstance(item.test, ast.Compare)
            and len(item.test.ops) == 1
            and isinstance(item.test.ops[0], ast.Eq)
            and ast.unparse(item.test.left) in probe.observations
        ]

    def literal(node: ast.expr, target: ast.FunctionDef) -> bool:
        return isinstance(node, ast.Constant) or (
            isinstance(node, ast.Name)
            and any(
                isinstance(item, ast.Assign)
                and len(item.targets) == 1
                and isinstance(item.targets[0], ast.Name)
                and item.targets[0].id == node.id
                and isinstance(item.value, ast.Constant)
                for item in target.body
            )
        )

    original_comparisons = comparisons(function(original))
    changed_comparisons = comparisons(new)
    if len(original_comparisons) != len(changed_comparisons):
        raise ValueError("Cross-stage repair must preserve observable comparisons")
    changes = 0
    for old_test, new_test in zip(
        original_comparisons, changed_comparisons, strict=True
    ):
        old_value, new_value = old_test.comparators[0], new_test.comparators[0]
        if ast.dump(old_value) == ast.dump(new_value):
            continue
        if probe.paired and isinstance(old_test.left, ast.Attribute):
            old_line, new_line = probe.legacy_text + "\n", probe.feature_text + "\n"
            paired_value = ast.parse(
                f"_legacy.{old_test.left.attr}.replace({old_line!r}, {new_line!r})",
                mode="eval",
            ).body
            valid = ast.dump(new_value) == ast.dump(paired_value)
        else:
            valid = not probe.paired and literal(new_value, new)
        if not valid:
            raise ValueError(
                "Cross-stage repair can only correct existing equality expectations"
            )
        changes += 1
        new_test.comparators[0] = old_value
    if not changes or ast.dump(original) != ast.dump(corrected):
        raise ValueError(
            "Cross-stage repair can only correct existing equality expectations"
        )


def observation_lines(source: str, probe: LegacyProbe) -> set[int]:
    return {
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Assert)
        and isinstance(node.test, ast.Compare)
        and ast.unparse(node.test.left) in probe.observations
    }


def infer_legacy_probe(
    suite: GeneratedTests,
    test: str,
    criterion: int,
    public_api: str,
    current_behavior: str,
    pinned_sources: list[str],
    baseline_message: str,
) -> LegacyProbe | None:
    """Recognize a narrow literal replacement with a pinned legacy counterpart."""
    import re

    tree = ast.parse(suite.python_code)
    target = next(
        (
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == test
        ),
        None,
    )
    if target is None:
        return None
    legacy_literals = set(re.findall(r'"([^"\n]{1,200})"', current_behavior))
    legacy_literals &= {
        node.value
        for source in pinned_sources
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    if len(legacy_literals) != 1:
        return None
    legacy_text = next(iter(legacy_literals))
    invocation_options = [
        (statement.targets[0].id, kw.arg, kw.value.value)
        for statement in target.body
        if isinstance(statement, ast.Assign)
        and len(statement.targets) == 1
        and isinstance(statement.targets[0], ast.Name)
        and isinstance(statement.value, ast.Call)
        for kw in statement.value.keywords
        if kw.arg
        and isinstance(kw.value, ast.Constant)
        and isinstance(kw.value.value, str)
        and 0 < len(kw.value.value) <= 200
        and kw.value.value != legacy_text
        and re.search(rf"\b{re.escape(kw.arg)}\b", public_api)
        and f"unexpected keyword argument '{kw.arg}'" in baseline_message
    ]
    if len(invocation_options) != 1:
        return None
    result, keyword, feature_text = invocation_options[0]
    literals = {
        item.targets[0].id: item.value.value
        for item in target.body
        if isinstance(item, ast.Assign)
        and len(item.targets) == 1
        and isinstance(item.targets[0], ast.Name)
        and isinstance(item.value, ast.Constant)
        and isinstance(item.value.value, str)
    }
    observations = set()
    anchored = set()
    for assertion in ast.walk(target):
        if not isinstance(assertion, ast.Assert) or not isinstance(
            assertion.test, ast.Compare
        ):
            continue
        comparison = assertion.test
        if (
            len(comparison.ops) != 1
            or not isinstance(comparison.ops[0], ast.Eq)
            or not isinstance(comparison.left, ast.Attribute)
            or not isinstance(comparison.left.value, ast.Name)
            or comparison.left.value.id != result
        ):
            continue
        value = comparison.comparators[0]
        text = (
            value.value
            if isinstance(value, ast.Constant)
            else (literals.get(value.id) if isinstance(value, ast.Name) else None)
        )
        if isinstance(text, str):
            name = ast.unparse(comparison.left)
            if f"\n{feature_text}\n" in text:
                anchored.add(name)
            else:
                observations.add(name)
    # Keep a complete output assertion intact; probe the remaining observations.
    if len(anchored - observations) != 1 or not 1 <= len(observations) <= 8:
        return None
    return LegacyProbe(
        defect=QualityDefect(
            test=test,
            category="assertion",
            criterion_number=criterion,
            evidence="The feature keyword masks observations of legacy behavior. A pinned projection checks whether a disputed equality is actually contradicted.",
            correction="Keep the exact full output assertion. Compare the disputed observations to the matching legacy call with only the diagnostic line substituted.",
        ),
        keyword=keyword,
        feature_text=feature_text,
        legacy_text=legacy_text,
        paired=True,
        observations=tuple(sorted(observations)),
    )

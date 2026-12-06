import json
from pathlib import Path

import httpx
import pytest

from task_factory.analysis import RepositoryIndex
from task_factory.discovery import (
    DiscoveryFocus,
    FeatureCandidate,
    FeatureDraft,
    generate_candidates,
)
from task_factory.feature_pipeline import review_candidates, run_feature_review
from task_factory.feature_review import FeatureReviewer, ReviewAssessment
from task_factory.llm import (
    ChatModel,
    FakeModel,
    ModelError,
    ModelProviderError,
    ModelSettings,
)
from task_factory.repository import CLICK_URL, RepositoryManager, git


@pytest.fixture
def snapshots(tmp_path: Path) -> tuple[RepositoryIndex, RepositoryIndex, Path]:
    repo = tmp_path / "fixture"
    repo.mkdir()
    files = {
        "src/click/core.py": "def report_mode():\n    return 'brief'\n",
        "tests/test_core.py": "from click.core import report_mode\n",
        "docs/output.md": "# Report mode\nThe report is brief.\n",
        "CHANGES.md": "# Changes\nDocument report mode.\n",
        "LICENSE.txt": "source and binary forms\nNeither the name\nAS IS\n",
    }
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "base")
    git(repo, "tag", "1.0.0")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "docs/output.md").write_text(
        "# Report mode\nAn extended report is available.\n"
    )
    git(repo, "commit", "-qam", "docs")
    upstream = git(repo, "rev-parse", "HEAD")
    return RepositoryIndex(repo, base), RepositoryIndex(repo, upstream), repo


def draft(number: int = 1) -> dict:
    return {
        "title": f"Fixture proposal {number}",
        "feature_domain": "Output",
        "current_behavior": "report_mode returns brief",
        "proposed_behavior": f"Fixture behavior variant {number}",
        "user_facing_api_changes": ["Add a mode option"],
        "use_case": "A local tool selects report detail",
        "source_files": ["src/click/core.py"],
        "existing_tests": ["tests/test_core.py"],
        "acceptance_criteria": ["Assert the selected report mode"],
        "backward_compatibility": "Keep brief as the default",
        "edge_cases": ["Empty argument"],
        "complexity": "small",
        "novelty_evidence": {
            "search_terms": ["report_mode", "extended report"],
            "rationale": "Hypothesis",
        },
    }


def assessment(**overrides: object) -> str:
    return json.dumps(
        {
            "current_behavior_confirmed": True,
            "bug_fix": False,
            "base_equivalence": "not_found",
            "upstream_equivalence": "not_found",
            "deterministic": True,
            "safe_and_local": True,
            "distinct": True,
            "explanation": "Fixture assessment",
            "citations": [
                {"evidence_id": "base-1", "quote": "def report_mode():"},
                {"evidence_id": "upstream-1", "quote": "def report_mode():"},
            ],
            "uncertainty": None,
            **overrides,
        }
    )


def responses(count: int) -> list[str]:
    return [
        value
        for number in range(1, count + 1)
        for value in ('{"symbols": ["report_mode"]}', json.dumps(draft(number)))
    ]


def test_candidate_pool_uses_targeted_context(snapshots) -> None:
    base, _, _ = snapshots
    model = FakeModel(responses(6))
    proposals = generate_candidates(base, model, 6)
    assert [item.candidate_id for item in proposals] == [
        f"candidate-{i:03d}" for i in range(1, 7)
    ]
    assert "def report_mode()" in model.prompts[1]
    assert "tests/test_core.py" in model.prompts[1]
    assert "Fixture behavior variant 1" in model.prompts[2]
    assert "Document report mode." not in model.prompts[1]
    with pytest.raises(ValueError, match="between 6 and 20"):
        generate_candidates(base, model, 5)


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"upstream_equivalence": "found"}, "Upstream equivalence: found"),
        ({"base_equivalence": "found"}, "Base equivalence: found"),
        ({"upstream_equivalence": "uncertain"}, "Upstream equivalence: uncertain"),
        ({"bug_fix": True}, "Proposal is a bug fix"),
        ({"deterministic": False}, "Acceptance criteria are not deterministic"),
        (
            {"safe_and_local": False},
            "Unsafe behavior or external services or credentials",
        ),
        (
            {"citations": [{"evidence_id": "base-1", "quote": "fabricated evidence"}]},
            "Assessment cites an unknown excerpt or an unverifiable quote",
        ),
    ],
)
def test_review_rejects_and_records_audit(snapshots, overrides, reason) -> None:
    base, upstream, _ = snapshots
    proposal = FeatureCandidate(candidate_id="candidate-001", **draft())
    model = FakeModel([assessment(**overrides)])
    decision = FeatureReviewer(base, upstream, model).review(proposal, [])
    assert not decision.accepted
    assert reason in decision.rejection_reasons
    assert decision.upstream_audit.revision == upstream.summary.base_commit
    assert "CHANGES.md" in decision.upstream_audit.searched_files["changelog"]
    assert "docs/output.md" in decision.upstream_audit.excerpted_files
    assert "An extended report is available." in model.prompts[0]
    assert decision.uncertainty


def test_exact_and_semantic_duplicates_are_rejected(snapshots) -> None:
    base, upstream, _ = snapshots
    first = FeatureCandidate(candidate_id="candidate-001", **draft())
    same = FeatureCandidate(candidate_id="candidate-002", **draft())
    paraphrase = FeatureCandidate(candidate_id="candidate-003", **draft(2))
    model = FakeModel([assessment(), assessment(distinct=False)])
    decisions = review_candidates(
        [first, same, paraphrase], FeatureReviewer(base, upstream, model)
    )
    assert [item.accepted for item in decisions] == [True, False, False]
    assert "Duplicate" in decisions[1].rejection_reasons[0]
    assert "Semantically equivalent" in decisions[2].rejection_reasons[0]
    assert "Fixture behavior variant 1" in model.prompts[1]


def test_invalid_structured_responses(snapshots) -> None:
    base, upstream, _ = snapshots
    with pytest.raises(ModelError):
        generate_candidates(base, FakeModel(['{"symbols": ["report_mode"]}', "{}"]), 6)
    proposal = FeatureCandidate(candidate_id="candidate-001", **draft())
    decision = FeatureReviewer(base, upstream, FakeModel(["{}"])).review(proposal, [])
    assert not decision.accepted
    assert not decision.assessment


def test_pipeline_persists_proposals_and_audits(
    snapshots, tmp_path, monkeypatch
) -> None:
    base, upstream, repo = snapshots
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{repo.as_uri()}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", CLICK_URL)
    manager = RepositoryManager(tmp_path / "factory")
    pin = manager.prepare()
    assert pin.base_commit == base.summary.base_commit
    manager.report.parent.mkdir(parents=True)
    manager.report.write_text(
        json.dumps({"passed": True, "base_commit": pin.base_commit})
    )
    output = run_feature_review(
        manager, FakeModel(responses(6) + [assessment()] * 6), 6
    )
    assert len(json.loads((output / "proposals.json").read_text())) == 6
    assert len(json.loads((output / "reviews.json").read_text())) == 6
    assert (
        json.loads((output / "upstream.json").read_text())["revision"]
        == upstream.summary.base_commit
    )
    assert git(manager.repo, "status", "--porcelain", "--ignored") == ""


def test_proposal_prompt_spells_out_schema_limits(snapshots) -> None:
    base, _, _ = snapshots
    model = FakeModel(responses(6))
    generate_candidates(base, model, 6)
    for prompt in model.prompts[1::2]:
        assert "proposed_behavior: 1–400 characters" in prompt
        assert "existing_tests: 1–4 items, 1–400 characters each" in prompt
        assert "novelty_evidence.rationale: 1–400 characters" in prompt
        assert "novelty_evidence.search_terms: 2–6 items" in prompt
        assert "complexity: small, medium, large" in prompt
        assert "most relevant existing_tests" in prompt


@pytest.mark.parametrize(
    ("location", "bad_value", "error_type", "limit"),
    [
        (("proposed_behavior",), "x" * 401, "string_too_long", 400),
        (("existing_tests",), ["tests/test_core.py"] * 5, "too_long", 4),
        (("novelty_evidence", "rationale"), "x" * 401, "string_too_long", 400),
    ],
)
def test_proposal_correction_includes_exact_validation_bound(
    location,
    bad_value,
    error_type,
    limit,
    monkeypatch,
) -> None:
    monkeypatch.setattr("task_factory.llm.time.sleep", lambda _: None)
    original = draft()
    target = original if len(location) == 1 else original[location[0]]
    target[location[-1]] = bad_value
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return _draft_response(original if len(requests) == 1 else draft())

    model = _proposal_model(handler, attempts=3)
    proposal = model.complete("Propose a feature", FeatureDraft)
    assert proposal == FeatureDraft.model_validate(draft())
    assert len(requests) == 2
    messages = requests[1]["messages"]
    assert json.loads(messages[2]["content"]) == original
    correction = messages[0]["content"]
    assert "preserving the original proposal and evidence" in correction
    details = json.loads(correction.split("Validation issues: ")[1])
    assert details == [
        {"location": list(location), "type": error_type, "max_length": limit}
    ]


@pytest.mark.parametrize(("configured", "allowed"), [(1, 1), (2, 2), (3, 3), (5, 3)])
def test_proposal_correction_respects_attempt_budget(
    configured, allowed, monkeypatch
) -> None:
    delays = []
    monkeypatch.setattr("task_factory.llm.time.sleep", delays.append)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _draft_response({**draft(), "proposed_behavior": "x" * 401})

    with pytest.raises(ModelError, match=rf"after {allowed} attempt"):
        _proposal_model(handler, configured).complete("Propose a feature", FeatureDraft)
    assert len(calls) == allowed
    assert len(delays) == allowed - 1


def _proposal_model(handler, attempts: int) -> ChatModel:
    settings = ModelSettings.load(
        environ={
            "LLM_PROVIDER": "azure_openai",
            "AZURE_OPENAI_ENDPOINT": "https://fixture.openai.azure.com",
            "AZURE_OPENAI_DEPLOYMENT": "fixture",
            "AZURE_OPENAI_API_KEY": "placeholder",
            "TASK_FACTORY_LLM_MAX_ATTEMPTS": str(attempts),
        }
    )
    return ChatModel(settings, transport=httpx.MockTransport(handler))


def _draft_response(data: dict) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "fixture",
            "object": "chat.completion",
            "created": 0,
            "model": "fixture",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": json.dumps(data)},
                }
            ],
        },
    )


def test_reviewer_prompt_states_all_constraints(snapshots) -> None:
    base, upstream, _ = snapshots
    model = FakeModel([assessment()])
    proposal = FeatureCandidate(candidate_id="candidate-001", **draft())
    assert FeatureReviewer(base, upstream, model).review(proposal, []).accepted
    prompt = model.prompts[0]
    assert "200–300 characters, not words" in prompt
    assert "Never exceed 400 characters" in prompt
    assert "explanation: 1–400 characters" in prompt
    assert "uncertainty: 1–400 characters or null" in prompt
    assert "citations: 1–12 items" in prompt
    assert "quote: 1–400 characters" in prompt
    assert "exact quotes of at least 8 characters" in prompt
    assert "upstream_equivalence: found, not_found, uncertain" in prompt
    assert "distinct: boolean" in prompt


@pytest.mark.parametrize("field", ["explanation", "uncertainty"])
@pytest.mark.parametrize("corrects", [True, False])
def test_reviewer_corrects_length_or_reports_exhaustion(
    snapshots, field: str, corrects: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("task_factory.llm.time.sleep", lambda _: None)
    base, upstream, _ = snapshots
    proposal = FeatureCandidate(candidate_id="candidate-001", **draft())
    invalid = json.loads(assessment(**{field: "x" * 401}))
    corrected = {**invalid, field: "x" * 400}
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return _draft_response(corrected if corrects and len(requests) > 1 else invalid)

    reviewer = FeatureReviewer(base, upstream, _proposal_model(handler, attempts=3))
    decision = reviewer.review(proposal, [])
    assert len(requests) == (2 if corrects else 3)
    messages = requests[1]["messages"]
    assert json.loads(messages[2]["content"]) == invalid
    assert "preserve factual meaning, decisions and citations" in messages[0]["content"]
    assert json.loads(messages[0]["content"].split("Validation issues: ")[1]) == [
        {"location": [field], "type": "string_too_long", "max_length": 400}
    ]
    assert decision.accepted is corrects
    if corrects:
        assert decision.assessment == ReviewAssessment.model_validate(corrected)
    else:
        assert decision.assessment is None
        assert any(
            "Reviewer validation failed" in reason
            for reason in decision.rejection_reasons
        )


def test_reviewer_execution_failure_is_distinct_from_novelty(snapshots) -> None:
    base, upstream, _ = snapshots
    proposal = FeatureCandidate(candidate_id="candidate-001", **draft())
    denied = _proposal_model(lambda _: httpx.Response(401), attempts=3)
    with pytest.raises(ModelProviderError, match="http_401"):
        FeatureReviewer(base, upstream, denied).review(proposal, [])

    rejected = FeatureReviewer(
        base, upstream, FakeModel([assessment(upstream_equivalence="found")])
    ).review(proposal, [])
    assert rejected.assessment is not None and not rejected.accepted
    assert "Upstream equivalence: found" in rejected.rejection_reasons


def test_focus_rotates_across_indexed_modules_and_symbol_families(snapshots) -> None:
    _, _, repo = snapshots
    for module in ("formatting", "testing"):
        (repo / f"src/click/{module}.py").write_text(
            f"class {module.title()}First:\n    pass\n\nclass {module.title()}Second:\n    pass\n"
        )
        (repo / f"tests/test_{module}.py").write_text(f"from click import {module}\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "multiple domains")
    index = RepositoryIndex(repo, git(repo, "rev-parse", "HEAD"))
    focus_history = []

    class MockDiscovery:
        def complete(self, prompt, schema):
            if schema is DiscoveryFocus:
                catalog, _, prior = prompt.split("Catalog: ")[1].partition(
                    "\nPrior proposals: "
                )
                path, symbols = next(iter(json.loads(catalog).items()))
                assert len(json.loads(prior)) == len(focus_history)
                focus_history.append((path, symbols[0]))
                return schema(symbols=[symbols[0]])
            context = json.loads(prompt[prompt.index('{"source":') :])
            path = context["source"][0]["path"]
            assert path == focus_history[-1][0]
            return schema(
                **{
                    **draft(len(focus_history)),
                    "source_files": [path],
                    "existing_tests": context["existing_tests"][path][:1],
                }
            )

    proposals = generate_candidates(index, MockDiscovery(), 6)
    assert len({item.source_files[0] for item in proposals[:3]}) == 3
    assert {item.source_files[0] for item in proposals[:3]} == {
        item.source_files[0] for item in proposals[3:]
    }
    for module in ("formatting", "testing"):
        assert {
            name for path, name in focus_history if path.endswith(f"/{module}.py")
        } == {
            f"{module.title()}First",
            f"{module.title()}Second",
        }


def test_review_compares_user_visible_overlap_across_renamed_apis(snapshots) -> None:
    base, upstream, _ = snapshots
    original = FeatureCandidate(
        candidate_id="candidate-001",
        **{
            **draft(),
            "title": "Rank results using weight",
            "proposed_behavior": "Emit higher-weight results first, with stable ties",
            "acceptance_criteria": ["With ranks 1 and 5, emit the rank-5 item first"],
        },
    )
    renamed = FeatureCandidate(
        candidate_id="candidate-002",
        **{
            **draft(2),
            "title": "Allow priority ordering",
            "proposed_behavior": "List entries with greater priority ahead of lower-priority entries",
            "user_facing_api_changes": ["Add a priority attribute"],
        },
    )
    model = FakeModel([assessment(distinct=False)])
    decision = FeatureReviewer(base, upstream, model).review(renamed, [original])
    assert (
        "Semantically equivalent to an accepted candidate" in decision.rejection_reasons
    )
    prompt = model.prompts[0]
    assert "trigger, rules and observable result" in prompt
    assert "With ranks 1 and 5, emit the rank-5 item first" in prompt
    assert "Add a priority attribute" in prompt


def test_exclusion_profile_retrieves_locally_without_focus_calls(snapshots):
    base, _, _ = snapshots
    previous = FeatureCandidate(candidate_id="candidate-999", **draft(99))
    model = FakeModel(json.dumps(draft(n)) for n in range(1, 7))
    assert (
        len(generate_candidates(base, model, 6, prior=[previous], local_focus=True))
        == 6
    )
    assert len(model.prompts) == 6
    assert all(previous.proposed_behavior in prompt for prompt in model.prompts)
    assert "def report_mode()" in model.prompts[0]


def test_review_retrieves_named_definition_tail_without_keyword_hit(snapshots):
    from task_factory.feature_review import _retrieve

    _, _, repo = snapshots
    path = repo / "src/click/core.py"
    path.write_text(
        'def report_mode():\n    """Summary.\n'
        + "    More text.\n" * 20
        + '    """\n    return \'known-default\'\n'
    )
    git(repo, "commit", "-qam", "long documentation")
    index = RepositoryIndex(repo, git(repo, "rev-parse", "HEAD"))
    payload = draft()
    payload["user_facing_api_changes"] = ["Add report_mode option"]
    candidate = FeatureCandidate.model_validate(
        payload | {"candidate_id": "candidate-001"}
    )
    _, items = _retrieve(index, candidate, "base")
    assert any("return 'known-default'" in item.text for item in items)


def test_discovery_resumes_proposals_and_reuses_independent_review(
    snapshots, tmp_path, monkeypatch
):
    from task_factory.factory_services import FactoryServices
    from task_factory.factory_state import RunOptions
    from task_factory.feature_pipeline import UpstreamSnapshot

    base, upstream, repo = snapshots
    output = tmp_path / "run"
    output.mkdir()
    commit = base.summary.base_commit
    revision = upstream.summary.base_commit
    options = RunOptions()
    snapshot = UpstreamSnapshot(url=CLICK_URL, revision=revision, ref="refs/heads/main")

    class InterruptedModel(FakeModel):
        def complete(self, prompt, schema):
            if len(self.prompts) == 3:
                raise KeyboardInterrupt
            return super().complete(prompt, schema)

    model = InterruptedModel([*(json.dumps(draft(n)) for n in range(6)), assessment()])

    def service(mock):
        instance = FactoryServices(RepositoryManager(tmp_path), output, options, mock)
        monkeypatch.setattr(instance, "_upstream", lambda _: (repo, snapshot))
        monkeypatch.setattr(instance, "base_index", lambda _: base)
        return instance

    with pytest.raises(KeyboardInterrupt):
        service(model).discover(commit, 6, "", [], 1, set())
    resumed = FakeModel([*(json.dumps(draft(n)) for n in range(3, 6)), assessment()])
    instance = service(resumed)
    assert instance.discovery_calls_required(1, 6) == 4
    directory = instance.discover(commit, 6, revision, [], 1, set())
    proposals, reviews = instance.read_pool(directory, commit, revision)
    assert len(proposals) == 6 and not reviews
    reviewed = instance.review_pending(
        directory, proposals[0].candidate_id, commit, revision, []
    )
    assert (
        instance.review_pending(
            directory, proposals[0].candidate_id, commit, revision, []
        )
        == reviewed
    )
    assert len(instance.read_discovery(reviewed, commit, revision)[1]) == 1
    assert len(resumed.prompts) == 4


def test_named_class_review_includes_constructor_behavior(snapshots):
    from task_factory.feature_review import _retrieve

    _, _, repo = snapshots
    (repo / "src/click/core.py").write_text(
        "class Wrapper:\n    def __init__(self, func):\n        self.name = func.__name__\n"
    )
    git(repo, "commit", "-qam", "class constructor fixture")
    index = RepositoryIndex(repo, git(repo, "rev-parse", "HEAD"))
    proposal = draft() | {"user_facing_api_changes": ["Add a title option to Wrapper."]}
    candidate = FeatureCandidate(candidate_id="candidate-001", **proposal)
    _, evidence = _retrieve(index, candidate, "base")
    assert any("self.name = func.__name__" in item.text for item in evidence)


def test_uncertain_review_without_new_named_evidence_is_not_repeated(snapshots):
    base, upstream, _ = snapshots
    model = FakeModel(
        [
            assessment(
                upstream_equivalence="uncertain",
                uncertainty="Cannot find unknown_helper.",
            )
        ]
    )
    candidate = FeatureCandidate(candidate_id="candidate-001", **draft())
    first = []
    reviewer = FeatureReviewer(base, upstream, model)
    decision = reviewer.review(
        candidate, [], resolve_gaps=True, save_first=first.append
    )
    assert not decision.accepted
    assert len(first) == 1 and len(model.prompts) == 1
    assert reviewer.review(candidate, [], resolve_gaps=True, first=first[0]) == decision
    assert len(model.prompts) == 1

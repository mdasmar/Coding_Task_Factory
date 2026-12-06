# Autonomous architecture audit and decision record

## Decision

Retain the sequential LangGraph modular monolith, pinned Git source, isolated
Docker execution, Harbor scoring and artifact-backed SQLite persistence.
The observed failures are at model-to-artifact and artifact-to-stage
boundaries. A new framework or parallel candidate execution would increase
migration and accounting risk without fixing those boundaries.

Introduce operation-level routing at the StructuredModel boundary with
shared provider validation, one bounded escalation after structured
response failure and a single attempt ledger. Validate routing before
requests and record effective configuration identity for resume.
Keep the existing deterministic gates and CLI. Reuse completed discovery
drafts and review prefixes after interruption where provenance permits.
Do not break frozen package formats or historical run readers.

## Pipeline contracts

| Boundary | Inputs and persistent outputs | Verification, failure and recovery |
| --- | --- | --- |
| CLI and runner | RunOptions, RunIdentity, SQLite checkpoint | Locked run; synchronous graph checkpoints; resume verifies commit and artifact receipts |
| Repository analysis | Verified pinned checkout and baseline, RepositoryIndex | Deterministic source, symbols and bounded reads; failure stops before generation |
| Discovery and review | Base/upstream snapshots, FeatureCandidate, ReviewDecision | Model drafts and independent citations; invalid evidence or equivalence rejects; artifacts stored per round |
| Selection and requirements | Approved proposal, FeatureRequirements | Typed requirements and control-character validation; budget preflight and candidate rejection |
| Tests, review and repair | GeneratedTests, TestQualityReview, TargetedEdits | Distinct expectation classes, semantic and coverage gates, bounded scoped edits; unchanged full regeneration stops |
| Baseline | Generated tests and pinned regression IDs | Docker collection and intended failure checks; mismatch rejects; provider and environment failures stop safely |
| Solution | Approved requirements and verified baseline, SolutionEdits, patch and report | Exact source anchors, scope and shadowing guards; Docker replay checks features, compatibility and regressions |
| Packaging and validation | Verified Phase 5/6 artifacts, manifest, official NOP/Oracle evidence | Deterministic package checks; only verified outcomes accepted; transient Harbor retry bounded |
| Reporting and QA | Run journal, accepted packages, validation evidence | Deterministic summaries, mutation and repeatability reports; no model calls |

## Failure evidence and remaining risks

See the [historical root-cause matrix and run evidence](autonomous_reliability.md).
The two latest Sol fresh runs returned valid structured responses but failed
at novelty or semantic coverage. The only approved candidate exposed a
numbering mismatch between new-API guarantees and the coverage contract.
The requirement prompt now addresses that mismatch. The next run rejected
every proposal before Phase 5, so the change has no live downstream proof.

Existing fixes for masking, invalid source edits, escaping, shadowing and
default regressions remain in the normal pipeline. Remaining weaknesses
include sparse or ambiguous novelty evidence, semantic oversights in
generated suites, limited candidate throughput, and shared-verifier static
lint. Mutation survivors and concurrency hangs remain recorded; a worker
timeout cannot be counted as a mutation kill. Dependency-fetch and Azure
transport failures are external and do not justify routing to another model.

## Implementation and testing plan

1. Route by the existing operation names without inserting routing model
   calls. Keep the existing single-model default and bound escalation.
2. Preserve client-specific prompt budgets in review and repair, and use
   actual profile identity in metered requests and resume validation.
3. Persist discovery progress independently of the graph receipt so completed
   substeps can survive an interrupted node. Reject corrupt or mismatched
   progress.
4. Exercise routing, contract failures, resumed checkpoints and budget
   boundaries offline. Use live stage checks only after those pass.
5. Leave batching, Harbor isolation mode changes and semantic escalation
   beyond structured recovery for experiments supported by future evidence.

## Module and artifact inventory

- `__main__`, `__init__` and `factory_cli` expose preparation, discovery,
  stage execution, graph generation, resume, status, validation and QA.
  The graph uses `factory_runner`, `factory_state`, `factory_graph`,
  `factory_services` and `factory_journal`.
- `repository`, `baseline` and `analysis` pin Click, verify its regression
  baseline and read Git-backed source evidence. `discovery`, `feature_pipeline`
  and `feature_review` construct and check proposals. The standalone review
  command remains a compatibility path.
- `requirements_writer`, `feature_tests`, `test_repair`, `phase5`,
  `phase5_baseline` and `baseline_recovery` implement approved requirements,
  test contracts, scoped repairs and Docker baseline comparison.
- `phase6`, `solution_artifacts`, `solution_edits` and
  `solution_verification` bind approved inputs to checked edits and patch replay.
- `harbor_package`, `harbor_templates`, `harbor_verifier` and
  `harbor_validation` package the verified task and check official evidence.
  `quality`, `mutation` and `artifact_cleanup` handle QA, collection and
  maintenance. These paths require no model.
- `llm` implements the provider adapter and schema validation.
  `model_routing` adds validated profile selection and escalation.
  `execution_budget` carries deadlines across nested operations.
- `workspace` holds checkpoints, instructions, suites, diagnostics, and
  replay evidence. `outputs` holds packages and `reports/local` holds
  validation and submission evidence. `configs`, `docker`, `uv.lock`
  and `pyproject.toml` carry local configuration and build requirements.
  Environment files are credential inputs and were not dumped.

The inventory parsed 39 saved run summaries and 25 local Harbor validation
reports. Run stops were 24 candidate-budget limits, five model-budget limits,
one discovery-minimum stop, two interruptions and seven target completions.
The completed runs include artifact recovery and do not establish fresh
unattended success. The frozen package lint evidence contains five
`shared-verifier` findings. No frozen files were changed to silence them.

## Implemented boundaries and residual defects

Route configuration accepts only named pipeline operations and known
profiles. Primary profile budgets apply to prompt compaction and repair
batching. One alternate request is permitted after a terminal structured
response failure, subject to the same ledger and deadline. No provider,
transport, timeout or downstream semantic failure escalates. Provider and
transport exceptions from novelty review now reach the graph rather than
becoming rejected proposals. Candidate and stage attempt ceilings are
optional, as are reported-token and estimated-cost cutoffs.

The journal records attempts before dispatch and charges in-flight attempts
after reopen, even if completion data is missing. Per-request metadata is
kept in compatible SQLite tables alongside historical call records. Routed
configuration fingerprints exclude the key and guard reuse when the model
is next loaded. An atomic discovery receipt stores the proposal digest and
completed review prefix. Resume validates the prefix and source identities
before consuming remaining calls. An interruption before the full draft
batch receipt can still repeat generation. Code version and reviewer
policy migrations are not automatically reconciled for partially reviewed
historical runs. Stage artifact validators still own their domain schema.
This change keeps the graph's JSON state and package formats stable.

The best next optimization target is candidate quality per proposal
rather than reducing the batch minimum or removing independent review.
Current pipeline limitations include evidence-limited novelty rejection,
unproven fresh acceptance, possible unmetered tokens on transport failures,
and downstream repairs that can still produce semantically weak tests.
No trusted cache reuses generated outputs across fresh runs.

The existing one- and five-target graph tests exercise orchestration with
fixtures. New offline tests use the real provider adapter with recorded-shape
responses, charge both stages of escalation to one SQLite ledger, test
transport failure behavior, reopen a journal with an in-flight debit and
interrupt actual discovery review after the first saved decision. These
are integration checks, not evidence of live Harbor acceptance.

## Live routing result and next authorization

A two-attempt private smoke run used the example routes. GPT-5 mini
handled a structured probe under the metadata-repair operation at medium
effort. GPT-6.2 Sol handled a structured probe under the solution operation
at high effort. Both returned valid native structured output. This proves
deployment selection and request compatibility for those operations, while
the probes did not generate tests or a patch. Azure reported 186 input and
92 output tokens, including 64 reasoning tokens and zero cached tokens.
No deployment-specific prices were configured. The ledger is 181/186 and
five attempts remain.

For a new unattended verification, propose a **44-attempt ceiling**
using the five remaining attempts plus **39 new attempts**. Use at most
two six-proposal rounds (12 candidates), with 12 proposal/review calls per
round before retries, leaving about 20 attempts in the two-round case
for requirements, test generation, review, bounded repair and solution.
The nominal floor for one batch and one clean candidate is 16.
Historical runs reached downstream failure after 16 calls or rejected
all proposals after 12. Neither count establishes how many calls it will
take to produce an accepted task. A first-try independent confirmation
should have a separate 44-attempt allocation and a frozen configuration.
An optional focused stage experiment needs about 4–6 attempts and separate
accounting. The two deployment smoke attempts are already billed.

With authorization, validate profile aliases in the shell, then run:

```sh
TASK_FACTORY_MODEL_ROUTING_FILE=configs/model-routing.example.toml \
uv run --env-file .env task-factory generate --count 1 --pool-size 6 \
  --candidate-budget 12 --discovery-rounds 2 --model-budget 44 \
  --max-repairs 2 --run-output workspace/reliability-runs
```

No historical candidate artifacts are supplied. Stop on target acceptance,
terminal provider error, exhausted budget or deadline. Accept only with
official NOP 0.0, Oracle 1.0, matched original regression outcomes and
passing compatibility tests. This budget is not a guarantee.

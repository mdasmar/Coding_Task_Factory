# Factory workflow

Compiled LangGraph workflow. It runs one candidate at a time.

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	initialize_run(initialize_run)
	initialize_repository(initialize_repository)
	analyze_repository(analyze_repository)
	discover_candidates(discover_candidates)
	check_completion(check_completion)
	select_candidate(select_candidate)
	review_candidate(review_candidate)
	prepare_requirements_and_tests(prepare_requirements_and_tests)
	verify_baseline(verify_baseline)
	generate_reference_solution(generate_reference_solution)
	verify_reference_solution(verify_reference_solution)
	diagnose_test_failure(diagnose_test_failure)
	package_harbor_task(package_harbor_task)
	validate_with_harbor(validate_with_harbor)
	accept_candidate(accept_candidate)
	handle_failure(handle_failure)
	reject_candidate(reject_candidate)
	finalize_report(finalize_report)
	__end__([<p>__end__</p>]):::last
	__start__ --> initialize_run;
	accept_candidate -. &nbsp;success&nbsp; .-> check_completion;
	accept_candidate -. &nbsp;failure&nbsp; .-> handle_failure;
	analyze_repository -. &nbsp;success&nbsp; .-> check_completion;
	analyze_repository -. &nbsp;failure&nbsp; .-> handle_failure;
	check_completion -. &nbsp;discover&nbsp; .-> discover_candidates;
	check_completion -. &nbsp;finish&nbsp; .-> finalize_report;
	check_completion -. &nbsp;select&nbsp; .-> select_candidate;
	discover_candidates -. &nbsp;success&nbsp; .-> check_completion;
	discover_candidates -. &nbsp;failure&nbsp; .-> handle_failure;
	generate_reference_solution -. &nbsp;failure&nbsp; .-> handle_failure;
	generate_reference_solution -. &nbsp;success&nbsp; .-> verify_reference_solution;
	handle_failure -. &nbsp;finish&nbsp; .-> finalize_report;
	handle_failure -. &nbsp;reject&nbsp; .-> reject_candidate;
	handle_failure -. &nbsp;retry&nbsp; .-> validate_with_harbor;
	initialize_repository -. &nbsp;success&nbsp; .-> analyze_repository;
	initialize_repository -. &nbsp;failure&nbsp; .-> handle_failure;
	initialize_run -. &nbsp;failure&nbsp; .-> handle_failure;
	initialize_run -. &nbsp;success&nbsp; .-> initialize_repository;
	package_harbor_task -. &nbsp;failure&nbsp; .-> handle_failure;
	package_harbor_task -. &nbsp;success&nbsp; .-> validate_with_harbor;
	prepare_requirements_and_tests -. &nbsp;failure&nbsp; .-> handle_failure;
	prepare_requirements_and_tests -. &nbsp;success&nbsp; .-> verify_baseline;
	reject_candidate -. &nbsp;success&nbsp; .-> check_completion;
	reject_candidate -. &nbsp;failure&nbsp; .-> handle_failure;
	review_candidate -. &nbsp;failure&nbsp; .-> handle_failure;
	review_candidate -. &nbsp;success&nbsp; .-> prepare_requirements_and_tests;
	select_candidate -. &nbsp;failure&nbsp; .-> handle_failure;
	select_candidate -. &nbsp;success&nbsp; .-> review_candidate;
	validate_with_harbor -. &nbsp;success&nbsp; .-> accept_candidate;
	validate_with_harbor -. &nbsp;failure&nbsp; .-> handle_failure;
	verify_baseline -. &nbsp;success&nbsp; .-> generate_reference_solution;
	verify_baseline -. &nbsp;failure&nbsp; .-> handle_failure;
	verify_reference_solution -. &nbsp;failure&nbsp; .-> handle_failure;
	verify_reference_solution -. &nbsp;package&nbsp; .-> package_harbor_task;
	verify_reference_solution -. &nbsp;diagnose&nbsp; .-> diagnose_test_failure;
	diagnose_test_failure -. &nbsp;success&nbsp; .-> verify_baseline;
	diagnose_test_failure -. &nbsp;failure&nbsp; .-> handle_failure;
	finalize_report --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc

```

## Execution boundaries

| Stage | Model work | Deterministic work |
| --- | --- | --- |
| Initialize and analyze | None | Verify repository pin and Docker baseline. Index Python symbols, docs, and tests. Retrieve bounded excerpts. |
| Discover and review | Propose features and assess novelty and testability | Retrieve pinned and upstream evidence, check cited excerpts, track duplicate behavior and save snapshots |
| Prepare and verify baseline | Write requirements and tests, review quality, propose scoped repairs | Enforce structured constraints and coverage metadata. Apply targeted test edits and run isolated Docker suites. |
| Generate and verify solution | Produce or repair structured source edits | Validate exact anchors, reject unsafe paths and shadowing, apply a Git patch, and replay on a fresh pinned checkout |
| Package and validate | None | Render Harbor files, verify checksums, run NOP and Oracle, and check individual outcomes before acceptance |
| Quality reporting | None | Mutate changed source expressions, classify results, repeat Harbor runs, and collect evidence |

The graph processes candidates sequentially. Rejected proposals or candidate
failures return to selection. Repairable generated artifacts receive bounded
corrections within their stage. Transient Harbor infrastructure failures can
retry the validation node. Budget exhaustion, terminal provider failures, and
completion finalize the run with whatever evidence is available.

The SQLite checkpoint records graph state, artifact receipts, and model attempts.
Resume checks completed artifact hashes and the repository pin. Artifact recovery
can start a new run from saved discovery and a compatible Phase 5 baseline.
Per-call, stage, overall, candidate, and model-call budgets limit execution.
Transport retries count as attempts. No failed edit is applied approximately.

Every solution is verified in independent worktrees at the configured base commit.
Packages build from that commit with only the environment directory as build
context. Hidden tests and reference solutions are furnished to the designated
Harbor stages rather than copied into the initial agent image. The selected
packages use a network-disabled verifier. Validation and mutation reports
preserve failing evidence alongside successful runs.

## Operation-level model routing and recovery

```mermaid
flowchart LR
  Node[Graph stage] --> Contract[Prompt and structured response contract]
  Contract --> Router[Operation profile router]
  Router --> Primary[Configured primary]
  Primary -->|terminal structured failure with configured alternate| Alternate[One alternate attempt]
  Primary --> Ledger[Shared SQLite attempt ledger]
  Alternate --> Ledger
  Primary --> Gates[Semantic and deterministic stage gates]
  Alternate --> Gates
  Gates --> Artifacts[Validated artifacts and receipts]
```

The router selects a profile using the existing operation name. It makes
no inference request of its own. Transport, credential, rate limit and
semantic failures stay with the existing stage policy. Optional scope
limits stop requests before dispatch. Reported token and cost limits
apply to completed usage. Attempt reservations remain authoritative on
restart.

Discovery saves a checksummed proposal batch and reviewed prefix. After
interruption the factory resumes independent review from the next
candidate once it validates the pinned and upstream identities. Stage and
checkpoint receipts continue to guard completed pipeline transitions.
See the [audit and decisions](autonomous_architecture_audit.md) and
[configuration](../README.md#operation-level-model-routing).


### Automatic cross-stage recovery

After a feature-only solution failure, the graph may call
`diagnose_test_failure` once per candidate. It checks the Phase 5
checksums from the solution report, the failed test IDs and assertion
outcomes, and the approved criterion mapping. Deterministic inference
requires a literal keyword shown missing on baseline, an unambiguous
legacy literal in approved behavior and pinned Python source, and an
intact exact output assertion. Other shapes remain inconclusive.

The pinned Docker projection omits only that keyword and adapts
the expected literal without rewriting invocation inputs. A targeted
edit is authorized only after the disputed observation actually fails
on the original checkout. The repair adds the exact omitted-keyword
control and uses the matching observation with only the diagnostic
line substituted. AST validation rejects edits to unrelated assertions,
test identities or baseline classifications. The projected cases then
must pass, and the full semantic review, Docker baseline, fresh solution
patch replay and Harbor gates run again. Versioned Phase 5 directories
and distinct operation receipt IDs bind recovered Phase 6 results to
the right test suite. A second solution failure cannot re-enter
diagnosis. No extra model is called for inference.

### Incremental discovery and evidence resolution

Discovery produces the six-proposal minimum used by the factory before
scheduling candidate work. Each completed proposal is saved in an atomic
prefix with ordered IDs, pinned repository identities and prior proposal
inputs. Restarting replays the deterministic focus selection to restore
its counters. Only missing drafts are sent to the model.

The graph reviews candidates one at a time. A completed decision is
stored in a separate immutable candidate directory with the proposal
and upstream identity. This keeps the pool receipt stable as reviews
arrive. Existing approved artifacts retain their original shape and
continue through the existing requirements, test, solution, and Harbor
gates. Candidate rejection continues with the remaining pool. Acceptance
at the requested count leaves unneeded reviews unexecuted.

Initial review evidence includes bounded executable snippets ranked by
named APIs and related identifiers in the existing-behavior claim.
Non-executable overloads are ignored in this additional retrieval pass.
A final independent review can be attempted once when an otherwise
suitable candidate's first decision has a concrete evidence gap and a
new excerpt actually contains the named identifier. The first assessment
is persisted before the follow-up. Unresolved uncertainty remains
grounds for withholding approval. Exact duplicate screening and source
citation verification remain in place.

A fresh six-item pool now needs at least eleven model attempts before
starting: six proposals, one independent review and four minimum
downstream calls. This is a floor for the earliest approval. It takes
sixteen attempts to fund all six reviews plus downstream work if the
last candidate is approved. Structured-output retries and evidence
follow-ups can raise that cost. Proposal generation protects five
calls and candidate review protects four. Routing profiles are unchanged.

The final live verification exercised deferred reviews and candidate
replacement. Its budget guard stopped before reviewing candidate five,
with four calls reserved for downstream work. A repeated compatibility
metadata entry stopped the only approved candidate before Docker.
See the [verification evidence](autonomous_reliability.md#final-fresh-verification-of-incremental-discovery).

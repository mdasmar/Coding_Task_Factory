# Autonomous reliability investigation

The clean branch was already `improve/autonomous-reliability`, based on
`e55d149` (`submission-v1.0`). The frozen export's 724 indexed files and
five selections matched their saved hashes before development.

| Observed failure | Cause and existing safeguard | Offline reproduction and remaining verification |
| --- | --- | --- |
| Existing progressbar option and incorrect wrapping assumptions | Novelty approval did not establish the precise pinned signature or behavior. Retrieval now records evidence and the runtime requires an intended feature failure. | Compare archived reviews with the pinned signatures and Phase 5 outcomes. A reviewer can still overlook existing semantics. |
| Incomplete criteria, missing compatibility and unmapped tests | Model output did not cover specified behavior. Semantic review and deterministic mappings require matched criteria and baseline classifications. | Replay the pass_obj_attr unmapped fixture. Reviewers can still omit substantive defects. |
| Oversized structured replies and malformed output | Field lengths, incomplete responses and unsupported modes broke validation. The client now validates schema constraints, gives bounded correction feedback, and records response diagnostics. | Structured output tests exercise retry bounds. Live compliance remains model-dependent. |
| Missing API masking and tautologies | Broad exception handling or self-comparisons did not prove feature behavior. Prompt, AST and semantic review checks catch known patterns. | Compare saved alias repair failures and focused Phase 5 tests. |
| Unauthorized and omitted test edits | A replacement could alter unrelated tests. Scoped transactions preserve unaffected tests. Inspection also found isolation defects with no fixture could be silently omitted. | Scoped replacement tests verify target restrictions. Require a test edit or the authorized fixture edit for every defect. |
| Baseline mismatch and incompatible repairs | The claimed feature or expected exception differed from actual execution. The runner checks collection, classification, and original outcomes. | The depth cleanup revision failed on ImportError versus the approved AttributeError. Preserve that rejection. |
| Patch application, escaping and shadowing | The model reconstructed source, miscopied whitespace and escapes, or introduced a second definition. Exact matching and duplicate plain-definition checks reject those attempts. | Replay saved edit responses and solution edit tests. No approximate patch application. |
| Compatibility and original regression failures | A proposed wrapping implementation changed the original whitespace path. The replay and Harbor gates rejected it. | Compare the seven failed regression outcomes with the later exact two-line patch replay. |
| Literal NUL in an instruction | Generated prose contradicted an explicit UTF-8 example. A corrected version passed full validation. The requirements schema now rejects unexpected control characters. | Reproduce with the saved literal NUL and keep the original artifact unchanged. |
| Surviving and inconclusive mutants and a test cleanup hang | Wrapping assertions did not cover two defaults. Depth cleanup could block after a worker-release assertion failed. | Mutation logs distinguish behavioral failures from timeout and inconclusive outcomes. The saved tasks remain frozen. |
| TLS, transport and request deadlines | Historical network/TLS failures and HTTP 408 interrupted stages. SDK retries are disabled; application retries are bounded and charged. Terminal transport failures are separate from novelty. | Review request ledgers and graph failure routing. Actual provider availability is external. |
| Interrupted execution and exhausted budgets | Local journal retains completed stage receipts. Pending checkpoints support resume; a terminal exhausted run retains evidence. | Inspect saved receipts and existing resume/budget tests. |
| Harbor static lint and locked installation | The selected verifier shares its sandbox. Clean-install DNS and file-host connection failures were observed independently of task generation. | Static lint advisory is preserved and raw trial evidence remains valid. Verify fresh dependencies using the unchanged lockfile when networking permits. |

The run summaries available at inspection record 19 test-quality failure
classifications, four model-budget exhaustion classifications, and smaller
numbers of novelty, baseline, feature, compatibility, and patch failures.
Counts are recorded classifications rather than individual HTTP calls.

## Recovery after restart

The branch resumed clean at `3cb3ff4`, with `submission-v1.0` still at
`e55d149`. The frozen export's 724 hashes matched. The preflight run
`c706cd7f32b04f419b98388fbd7e774b` used zero calls. The saved checkpoint
and terminal summary for `f9cbc51e3ccc4fa8959ddde3713dc488` record six
proposals, six reviews, one novelty rejection, and generated requirements
for the next candidate. It exhausted its 20-call budget before test
generation. Azure reported 44,681 prompt and 32,380 completion tokens over
474.618 seconds. Six calls selected focus; one proposal attempt timed out.
The terminal run was preserved. There was no authenticated smoke call.

Fresh LangGraph discovery now uses the existing local focus selector on
every run. The selector still rotates modules and retrieves exact source
excerpts. Proposal generation, independent review, baseline execution
and all acceptance gates remain in the pipeline. The 240-test suite,
Ruff checks and Git diff checks passed. Azure HTTPS returned HTTP 200
without credentials. Docker 29.10.1, Harbor 0.25.0 and uv 0.13.10 were
available. The fresh locked install started before interruption has no
confirmed completion record.

## Fresh unattended verification after recovery

Run `e16fa71dafd74d689e206f88a75e163c` started with a new discovery
batch and no saved candidate artifacts. It ran without runtime
intervention. Six proposal calls and six independent review calls
completed with zero model focus calls. The graph rejected four candidates
for novelty or evidence, one as equivalent, and the remaining candidate
for test quality. The model marked all seven tests as baseline passes
and both bounded repairs returned the same classification defect.
The runner correctly withheld Docker baseline, solution generation, and
Harbor trials. The terminal reason was `candidate_budget_exhausted`.
No task was accepted and no independent confirmation could follow.

The 508.501-second run used 16 calls, reporting 55,232 input and
44,566 output tokens. Across the two billed runs, 36 attempts produced
99,913 reported input and 76,946 output tokens. The controlled cumulative
ledger is 146/150. Four remaining calls cannot fund the factory's six
fresh proposals, even before independent reviews and downstream stages.

The generated-test response schema now requires at least one fail-to-pass
and one baseline-pass expectation so malformed classifications reach
structured retry before consuming test-quality repair cycles. Existing
static and Docker gates still check the actual behavior. The saved
all-pass shape is covered by an offline regression test. The correction
has no fresh live verification under the remaining budget. Future
work should improve candidate throughput without weakening novelty
evidence, and should keep a dedicated downstream model budget when
planning discovery. The two runs do not justify changing deployments.

## Offline discovery, repair and budget follow-up

The saved discovery batch and reviews in
`workspace/reliability-runs/e16fa71dafd74d689e206f88a75e163c/`
support the following conclusions. Discovery prompts were not retained
verbatim. Their input shape was inspected in code and the excerpts in
saved reviews were compared with the pinned source.

| Candidate | Proposed behavior | Evidence and rejection assessment |
| --- | --- | --- |
| 001 batch | Preserve an incomplete trailing tuple when requested | Base and upstream quotes show zip dropping the remainder. The reviewer also cited the proposal ID as though it were source, with fabricated example citations. The evidence gate correctly rejected the review, but the record does not establish a defective or non-novel proposal. |
| 002 FuncParamType | Fall back to a name for callable objects without `__name__` | The review surfaced a similarly named info class, docs and a range test instead of the constructor. The pin assigns `func.__name__` directly. The rejection remains justified as a crash fix with unspecified fallback precedence, although the evidence gap was avoidable. |
| 003 shell completion | Sort suggestions lexicographically by default, with provider-order opt-out | The review cited the existing dispatcher signature and ordering evidence. Score-based ordering in the frozen collection is related but does not implement this rule. The proposed default changes behavior and requires explicit compatibility scoping. The dispatcher delegates to shell-specific formatting and requires a valid completion instruction. The saved tests explicitly passed a missing `sort` keyword, so marking them baseline-pass was incorrect. Their doubles and invocation assumptions still require semantic and Docker verification. |
| 004 command naming | Preserve capitalization when requested while retaining underscore and suffix rules | The review showed imports, other decorators and docs, missing the executable command implementation. The pinned command does lowercase and strip the documented suffixes. This was an evidence-limited rejection, not proof of an unsuitable feature. The new retrieval finds the implementation after the overloads. |
| 005 option suggestions | Sort displayed suggestions lexicographically | The quoted text itself was inaccurate, but the pinned helper sorts suggestions and NoSuchOption calls it. Rejection for existing behavior was correct. The additional semantic-equivalence label is unsupported by the saved accepted proposal, which concerns shell completion. |
| 006 textual result | Expose decoded mixed output with fixed UTF-8 surrogateescape | The premise that callers must decode raw bytes was false. The existing Result.output decodes mixed bytes using the runner charset and replacement and normalizes CRLF. The proposed decoding policy differs, so API overlap alone does not establish exact equivalence. Existing output properties were weakly represented in the excerpts. |

Discovery now includes bounded executable tails for selected functions and
asks the generator to corroborate the premise before proposing changes.
Review adds source excerpts for explicitly named definitions and prefers an
implementation over short overload declarations. It explicitly prohibits
proposal IDs as citations. Exact evidence validation still applies.
Candidate order is unchanged and no historical proposal was substituted.

All three saved responses for candidate 003 failed offline schema replay
because all seven expectations were baseline-pass. The receipt-backed
recovery kept the approved instruction and discarded the invalid suite.
Initial generation and full regeneration use the same response schema.
Targeted repair applies scoped edits and revalidates the resulting suite
without relabeling tests. The client now gives specific sanitized retry
feedback for missing expectation classes. Exact no-progress regeneration
stops without another repair call. These changes do not certify that a
suite exercises the correct behavior.

The pre-restart 20-call run used six focus calls, seven proposal attempts,
six reviews and one requirements call. The 16-call later run used six
proposals, six reviews, one requirements call, one test generation and
two repair calls. Fresh discovery now checks that enough attempts remain
for a full proposal and review batch plus four downstream calls, and
its retries cannot spend those four. A fresh approved candidate requires
four calls at entry and Phase 5 cannot consume the last solution call.
Four is a minimum, not a success estimate. Approved artifacts remain
reusable. A reserve stop can leave partial discovery artifacts on disk
without an accepted candidate.

### Proposed live plan, pending approval

Use GPT-5 mini throughout the next fresh run. The observed failures include
source grounding, fabricated citation IDs and test classifications. They
justify a targeted comparison if test failures persist after these fixes,
but do not establish that a stronger model will solve the pipeline.
The current configuration selects one model or Azure deployment per run,
with per-operation timeout defaults, rather than separate stage models.

Request **26 additional attempts** to combine with the four unspent
attempts for one 30-call run. The nominal floor is 12 calls for six
proposals and six reviews plus four downstream calls. Historical retries
and repair failures motivate a 14-call cushion. No valid candidate in one
batch remains a plausible outcome. Use six candidates, one discovery round,
and up to two repair cycles. Protect at least four downstream attempts
during discovery, one for solution generation during test work, and
plan for roughly 8–12 downstream attempts with repairs.

```sh
uv run --env-file .env task-factory generate --count 1 --pool-size 6 \
  --candidate-budget 6 --discovery-rounds 1 --model-budget 30 --max-repairs 2 \
  --run-output workspace/reliability-runs
```

Success requires an accepted package, Harbor NOP 0.0 and Oracle 1.0,
passing compatibility checks, and matching original outcomes, without
human intervention. Stop on terminal rejection, transport failure or
budget exhaustion. Reserve any independent confirmation for a separate
fresh run with explicitly approved funding.

A potential comparison is a separate saved-candidate experiment with
two six-attempt caps, requiring up to 12 separately authorized attempts
and approval for the second deployment. Use identical pinned source,
saved requirements, prompt settings, schemas, and test review and Docker
gates. Run the original model first. Use an explicitly approved stronger
deployment only for the second arm, through a separate local environment
file. Measure structured responses, semantic coverage, repair and
baseline success, calls, tokens and time. This compares test-generation
and repair behavior. It provides no fresh unattended generation evidence.

```sh
uv run --env-file MODEL_ENV task-factory generate --count 1 \
  --candidate-budget 1 --discovery-rounds 0 --model-budget 6 --max-repairs 2 \
  --discovery-dir SAVED_DISCOVERY --phase5-dir SAVED_PHASE5 --regenerate-tests \
  --run-output workspace/reliability-model-comparison
```

Compare Phase 5 outcomes even if the run exhausts its allowance before
solution generation. The four authorized attempts remain untouched.

## GPT-6.2 Sol experiment

OpenAI SDK 2.54.0 uses Azure deployment names against the configured
`/openai/v1/chat/completions` route. This workflow uses response schemas
without function tools. Added opt-in reasoning effort without model-name
heuristics, omission of sampling temperature when reasoning effort is
set, and accounting for provider-reported reasoning and cached tokens.
GPT-5 mini defaults are unchanged. The Sol experiment keeps native
structured output with JSON fallback, no explicit completion cap, the
24,000-character prompt cap and operation-specific timeouts. The effective
deployment was verified with the process-level override because the
execution shell otherwise resolved the stale local GPT-5 mini deployment.

The shell-completion candidate was excluded from focused debugging:
it overlaps the prior completion-order feature and its saved criteria
require observing absence of extra CPU or memory costs without a
deterministic oracle. The exception-export candidate has saved,
provenance-checked requirements and a GPT-5 mini test-generation failure.
Its diagnostic run uses those requirements but regenerates tests.

The first exception-export diagnostic run, `71addadfa3dc4c14967e3ddba983c451`,
generated a schema-valid suite in one Sol call. Local review could not
fit the configured request cap. Replaying request construction offline
measured 30,475 characters after compaction. The experiment uses a
36,000-character process override based on that evidence. The default
stays at 24,000. The follow-up, `5b5c64ed4d264a529e93291937fd45ec`,
reused the suite, ran review, one targeted repair and review again.
The final reviewer found a hint assertion that could pass with the
wrong value and a context-insensitive fixture. The quality gate rejected
the suite before Docker execution. Five Sol requests had been recorded
including smoke when the fresh run `d48ae78a66c64f0a8b4f5a44ca0daed5`
started. It has a 30-attempt hard cap and uses no historical candidate
requirements, tests, or solution.

The first fresh Sol run used 16 calls and no manual runtime intervention.
Five novelty reviews declined or could not verify the premise. Candidate
003, binary-stream output for shell completion, reached semantic review.
Its test for independent handler stdout exercised a new API, but the
approved guarantee was only in backward-compatibility prose. The saved
coverage repair removed an invalid classification but could not map that
test to a numbered criterion. No Docker baseline or Harbor trial ran.
Requirements and test prompts now state that new-API guarantees need
numbered criteria, including preservation of old behavior while using
the new API. Coverage and compatibility gates are unchanged.

The second fresh run, `bce25aea24584f5fb7dc18045cfd1116`, ran
unattended with a 19-attempt cap after the coverage prompt correction.
It generated six proposals and rejected all six at novelty review,
using 12 calls over 289.194 seconds. Saved reviews frequently recorded
uncertain equivalence or insufficient confirmation of current behavior.
The caller-provided stream proposal also had acceptance checks that
could miss unintended changes in source dispatch. This run did not
exercise the revised downstream coverage prompts. It would be premature
to loosen evidence gates on the basis of these outcomes.

Across both fresh Sol batches, one of twelve proposals passed review,
compared with one of six in the latest historical GPT-5 mini batch.
The first fresh Sol batch reached semantic coverage repair; neither
model produced a fresh accepted task in the runs compared. These runs
used different prompts, code, model settings and stochastic inputs.
The comparison does not isolate model capability. Attempts per fresh
accepted task and successful patch rates are unavailable because these
runs produced no accepted tasks and reached no solution generation.

The Sol ledger contains 33 requests, including one smoke, four focused
requests and 28 fresh-run requests. Reported totals are 125,288 input
and 78,345 completion tokens, including 53,454 reasoning tokens;
15,456 input tokens were reported cached. Controlled cumulative usage
is 179/186, leaving seven. Seven is below the sixteen-call fresh
preflight minimum. No independently successful confirmation or cost
estimate is available. The five frozen packages remain unchanged.

## Routed unattended run with 44 authorized attempts

Run `72eec7bb946f40d4ad7e79c67697a5fd` used the example routing file
with six proposals per round, candidate budget twelve, two rounds, and
two repair cycles. Structured output was Azure native with JSON fallback.
There were no model configuration or artifact changes while it ran.
It consumed 32 attempts over 654.040 seconds.

All six first-round proposals were rejected. In round two, only
“Customize the retry message in click.confirm” passed novelty review.
Eleven rejections recorded missing current-behavior confirmation, uncertain
equivalence and/or inadequate testability. An evidence-limited rejection
is not proof that the proposal was equivalent. The saved first-round
callable-backed type review omitted the constructor on both snapshots.
Its source excerpt instead described a composite type.

The approved candidate generated requirements and tests. Review requested
a repair for weak stream assertions and missing legacy keyword coverage.
The targeted repair was accepted on the second review. Docker baseline
then verified 55 intended failures, three compatibility passes and all
2,459 original outcomes. No metadata repair or escalation ran, so all 32
calls routed to Sol.

Every solution attempt passed 54 of 55 feature cases, all three
compatibility cases and all 2,459 regressions. The same generated stderr
assertion failed each time. The targeted test repair had introduced an
expected split between prompt/input output and stderr. A read-only,
network-disabled Docker replay of the pinned Click code confirmed that
stderr mode already writes the prompt, input echo and diagnostic to
stderr, leaving stdout empty. The test's missing keyword failed before
the bad assertion on baseline. The second implementation tried direct
stream writes, while the third repeated the first implementation.
Neither may be accepted. The remaining candidates were rejected and the
run ended at candidate budget exhaustion. No Harbor package was created.

After termination, source retrieval was extended to include constructors
of explicitly named classes. Offline replay now finds the previously
missing constructor in both recorded snapshots. Test generation and
review now ask for pinned evidence or a paired legacy invocation for
unchanged stream behavior. Repair skips redundant Docker verification
when exact structured edits already failed non-infrastructure validation
within the same candidate solution run. Exact repeats keep the prior
negative outcome and provenance. No approved artifacts or validation
thresholds were changed.

The ledger recorded 29 medium-effort Sol requests (527.753 seconds)
and three high-effort Sol requests (75.474 seconds), all structurally
successful. Distribution: 12 proposals, 12 novelty reviews, one
requirements, one test generation, two quality reviews, one test repair,
one solution generation and two solution repairs. Azure reported 121,295
input tokens, including 12,896 cached, and 34,628 output tokens, including
17,613 reasoning. No verified contract pricing is configured.
Cumulative usage is 213/225. Twelve remaining attempts cannot satisfy
the sixteen-call fresh preflight. A further 44-attempt fresh run would
need 32 additional attempts. Live effectiveness of the changes remains
unverified.

## Cross-stage attribution of the confirmation failure

The saved run's contract changes only the retry diagnostic. Criterion 4
requires literal whitespace and the selected stream. Criterion 6 preserves
the prompt and its stream. The original whitespace case asserted the exact
combined transcript and used substring checks on individual streams. The
first semantic review correctly found those substring checks too weak and
asked for independent legacy keyword coverage. The targeted repair added
exact stream assertions but invented where the prompt suffix and echo
were written. The second review approved those assertions. Coverage
validation validated the mapping to criterion 4 without executing it.
Baseline verification observed the expected missing-keyword TypeError
before any stream assertion ran.

Solution attempts 1 and 3 had identical edit hashes. Attempt 2 changed
stream-writing code. The three runs failed at the same case despite
passing the compatibility and regression checks. The prompt for solution
repair deliberately provided the failed test function and failure category
without the hidden assertions, values or pytest transcript. That boundary
protects the tests but did not give the solution writer independent
evidence to tell which component was defective. Repeated failures now log
an inconclusive attribution signal for distinct edits with the same
feature failures. Exact failed edits remain ineligible for a duplicate
Docker run. Neither signal authorizes a test edit.

The generic `--legacy-probe` recovery option checks that a receipt-backed
test maps to an approved criterion. A reviewer supplies the target,
one literal keyword to omit, the corresponding literal legacy value and
the observable comparisons in a JSON descriptor. The factory projects
only that case, runs it on the clean pinned baseline inside Docker and
requires a normal assertion failure at a named observation. The scoped
repair can only change existing expected operands, using literals or
local literal bindings. The factory preserves all other source,
classifications and requirements. The same projected cases must pass
after repair. The semantic reviewer receives the pinned observation and
still assesses the full suite. Full Docker baseline, solution verification,
fresh patch replay and Harbor remain required. The probe describes
legacy behavior independently of the proposed solution and never enters
the task package.

This probe supports narrow optional-argument changes with an identifiable
legacy counterpart. General inference of safe legacy probes and
automatic graph re-entry from a terminal solution failure are unverified.
Ambiguous diagnosis is not treated as an invalid test. Existing prompts
ask for paired legacy checks for unchanged behaviors when the baseline
would otherwise stop at an absent API.

### Discovery audit

The eleven recorded novelty rejections were evidence-limited. None of
them definitively established equivalence. Testability flags on five
proposals describe the recorded review; several explanations still outline
deterministic local tests.

| Round and ID | Proposal | Observed review or retrieval limit |
| --- | --- | --- |
| 1 / 001 | Direct-input predicate | Saw ordinal explicitness but omitted enum and provenance context; testability flag was negative despite concrete cases. |
| 1 / 002 | Name callable-backed types | Retrieved a composite type instead of the callable constructor on both snapshots; constructor retrieval already corrected and replayed offline. |
| 1 / 003 | Silent shell completion probe | Dispatcher signature lacked the body and registry/fallback behavior. |
| 1 / 004 | Keyword injection through pass_obj | Saw positional forwarding and a related adapter; equivalence remained uncertain. This alone does not establish overlap with the accepted attribute decorator. |
| 1 / 005 | Per-instance exception exit code | Saw class default, without sufficient constructor and exception handling evidence. |
| 1 / 006 | Result tail as bytes | Saw text-capture plumbing, without the Result bytes accessors. |
| 2 / 001 | Table width floors | Saw cell-only width measurement; alternative APIs remained uncertain. |
| 2 / 002 | Confirmation retry diagnostic | Both snapshots show a hard-coded diagnostic; accepted. |
| 2 / 003 | Escape filename control characters | Formatter lacks the option; other renderers and caller paths were incompletely evidenced. |
| 2 / 004 | Enclosing context by offset | Saw top-entry lookup only; other ways to access earlier contexts remained uncertain. |
| 2 / 005 | Callback processing priority | Retrieved ordering documentation without the implementation that confirms tie-breaking. |
| 2 / 006 | Callable-free metadata | Retrieved a parent method without the subclass override. |

With ordered review, the second-round approval arrived at proposal 2.
Processing it immediately could have deferred the remaining four paid
novelty reviews. The observed scheduler materializes a reviewed batch
before yielding candidates. This change preserves that behavior and
the six-proposal minimum, rather than introducing partially reviewed
artifacts into discovery recovery. Future work can persist pending
reviews explicitly and reinstate them if the approved candidate fails.
Candidates were parametrized across stream choice, custom suffix/default
formatting, omission and explicit None, retry policy, abort and input.
These exercise distinct requirements, although the Cartesian product has
overlapping combinations. The focused repair preserves all existing cases.

### Focused recovery evidence

The read-only offline projection replay reproduced the exact stderr
case failure on pinned Click. Run `510ebc04d5b642c290a9f5fed853a86c`
then used one live targeted repair. Both projected cases passed after
the model changed only the two expected stream operands. Its semantic
review nevertheless repeated the stdout claim contradicted by Docker and
withheld criterion 4. That run stopped before a full baseline,
consuming two Sol medium calls. The reviewer had received the updated
test but lacked the projection results. The pinned failure and
post-repair passing case IDs are now included in the review payload.

A second focused run, `7b04fcb5c40547f693aec842cc5f11a2`, supplied the
actual Docker output and the post-repair check to semantic review. It
used two more Sol medium calls and was again rejected for the same claim
contradicted by the probe. This ruled out simply attaching the external
receipt as a reliable fix for this case.

The paired repair mode therefore admits an additional exact
omitted-keyword invocation in the named test and checks the AST against
the original invocation. Changed comparisons must read the corresponding
observation from that independent result with only the diagnostic line
substituted. The graph still requires the offline projection, unchanged
comparisons and test identities, and semantic re-review. This allows the
reviewer and eventual solution verifier to see or exercise the legacy
comparison inside the test itself. Run
`21a86c03fcf74442afa9a44457e6d82e` passed review and full Docker baseline
with this mode. The preserved instruction and expectations match the
historical run byte for byte.

### Next fresh verification

No fresh discovery was launched during the focused recovery. The prior
fresh run used 24 calls for two proposal/review rounds and eight
downstream calls for one approved candidate. The paired recovery adds
evidence that a targeted repair and semantic re-review can clear the
identified blocker. It does not establish a fresh success rate or show
an economy route on this operation. Coverage metadata repair remains
the bounded GPT-5 mini route; deterministic probe execution uses no
model.

Plan for 36 total available attempts before launching two six-proposal
rounds. This covers the observed 32 calls and four contingency calls.
Retain the built-in four-call downstream preflight floor and budget
for up to twelve downstream calls if both complete batches are used.
If a second candidate needs repair, the run may still stop at its cap.
Stop on validated acceptance, exhausted budget or an infrastructure
blocker. An early successful candidate may avoid the second round.
After explicit authorization, use:

```bash
export LLM_PROVIDER=azure_openai
export TASK_FACTORY_MODEL_ROUTING_FILE=configs/model-routing.example.toml
uv run --env-file .env task-factory generate --count 1 --pool-size 6 \
  --candidate-budget 12 --discovery-rounds 2 --model-budget 36 \
  --max-repairs 2 --run-output workspace/reliability-runs
```

### Final focused outcome

Run `21a86c03fcf74442afa9a44457e6d82e` accepted 1/1 tasks. Baseline
recorded 55 intended feature failures, three compatibility passes and
all 2,459 original outcomes. The first generated patch passed all 55
feature and three compatibility cases and matched all 2,459 original
outcomes on an independent checkout. Official Harbor NOP and Oracle
passed with rewards 0.0 and 1.0, respectively.

- Run summary (development history)
- Experimental package (development history)
- Official Harbor validation report (development history)

The three focused runs used seven calls in total. All routed to Sol,
with three medium test repairs, three medium semantic reviews and one
high solution generation. There were 32,409 input tokens (11,280
cached), 7,108 output tokens (4,465 reasoning), and 167.096 seconds of
request latency. The accepted run used three calls. No pricing was
verified. Cumulative usage is 220/225 with five remaining. The proposed
36-call fresh verification would require 31 additional authorized
attempts. This result is focused artifact recovery with a supplied
probe descriptor. Fresh unattended acceptance remains unverified.

Final checks passed with 254 factory tests, uv sync, Ruff lint and
format checks, and git diff --check. All 724 frozen export hashes
matched, the submission tag still resolves to e55d149 and pinned
Click was clean.

## Automatic cross-stage replay and fresh verification

The prior accepted recovery used an external descriptor to select the
keyword, literal diagnostic values, criterion and observations. Everything
after that selection ran inside the factory. Failed solution verification
previously had edges only to packaging and failure handling.

The automatic path now infers that narrow descriptor from pinned source,
approved text, the checked baseline failure type and approved test,
and the saved solution assertion outcome. Independent Docker projection
remains the authority for whether an edit is allowed. The repair AST
must keep all original test behavior outside the comparison allowlist.
It may add only the exact legacy invocation in paired mode. This does
not infer arbitrary legacy behavior or repair disputed requirements.
An inconclusive diagnosis leaves the candidate unaccepted. Recovered
artifacts and receipt keys are distinct from the unsuccessful versions.

The initial replay showed an overly strict inference filter. The combined
transcript literal also appeared as the expected value of stdout in
one branch. The corrected filter recognizes observations that sometimes
compare against other values while preserving an independent exact
transcript check. The second replay, `d34f076c79b240259692372779c8055b`,
reused the original failed Phase 6 receipt at the failure boundary
and fed the recorded repair, review and solution outputs through the
real graph. It inferred the probe without a descriptor, exercised
both Docker projections, passed semantic coverage and Docker baseline,
replayed the reference patch on a fresh checkout and accepted the task
in official Harbor NOP and Oracle with 0.0 and 1.0. It recorded zero
Azure calls. This was a recorded-response replay.

Novelty retrieval now also selects the first executable lines of a
matched API when signature and tail excerpts omit that location. This
happens before review and does not add a model call. The six-proposal
batch and full-review checkpoint contract remain. Processing an approved
candidate before all reviews would require stable receipts for immutable
proposal and review-prefix artifacts so a later review cannot invalidate
completed candidate evidence. That change was deferred. Model routing
is unchanged. Inference is deterministic and does not add an economy or
strong-model operation.

Harbor 0.25.0 separate verifier mode starts an independent environment
and transfers declared artifacts rather than the candidate's worktree.
Changing the flag alone would make the verifier see the wrong checkout.
The existing shared-verifier advisory stays visible. An isolation
migration needs an independently validated submission artifact format
and both official trials. Neither the frozen submission nor the
previously accepted experimental package was changed.

Pre-live checks passed with 258 tests, uv sync, Ruff lint and format,
git diff --check, a clean pinned Click checkout and all 724 frozen
export hashes. The fresh cap is 36. Two full proposal/review batches
can cost 24 calls, the historically observed downstream path took
eight, and one automatic recovery needs at least three more. The
discovery preflight still reserves four downstream calls. A recovery
requires three available calls and reserves one for post-recovery
solution generation.

### Fresh unattended acceptance

Run `b488421c9833495eb5a7aaea180362c6` used the configured Azure router,
six proposals per round, up to two rounds, candidate cap 12, model cap
36 and two possible repairs. The graph ran without a supplied candidate,
prior requirements, tests, solution, probe descriptor or runtime changes.
It reached the target in one round. Candidate 003, “Route shell completion
results to a caller-provided stream”, passed independent novelty review
and all downstream gates. Five other proposals were rejected by novelty
review. Four had unresolved equivalence on both snapshots. The fifth,
an explicit ClickException exit status, also lacked confirmed baseline
behavior and a deterministic acceptance assessment.

GPT-5 mini repaired an unmapped test entry in coverage metadata without
changing generated test code. The schema and semantic review then passed.
No cross-stage diagnosis was needed in this live run. The first solution
patch passed fresh replay. Baseline and Harbor NOP recorded all 11
feature cases failing as intended; solution replay and Harbor Oracle
passed 11/11. All four compatibility cases and all 2,459 recorded
regression outcomes matched in both official Harbor 0.25.0 trials.
NOP reward was 0.0 and Oracle reward was 1.0.

The run used 17 successful requests over 416.679 seconds. Sol used 16
calls and reported 57,465 input, 16,243 output and 7,550 reasoning
tokens. GPT-5 mini used one call and reported 3,392 input, 2,892 output
and 2,688 reasoning tokens. Totals were 79,992 tokens, including 6,608
cached input tokens and 10,238 reasoning tokens within the output
count. No verified pricing is configured. The cumulative ledger
is 237/256, with 19 attempts remaining.

- Fresh run summary (development history)
- Fresh task package (development history)
- Official Harbor report (development history)
- Verified implementation and routing hashes (development history)

The execution source and routing configuration are snapshotted with
verified archive hashes alongside the run. Environment credentials are
excluded. This is one fresh unattended acceptance. An independent fresh
confirmation remains pending. The 19-call balance can cover a tightly
bounded one-round confirmation, but cannot cover the two-round verified
plan. The original submission and previous confirmation task are intact.

## Independent fresh confirmation

The confirmation started from commit
`22f4c368044879b8f7ffcbc19e13e970100dd735`. All runtime files matched the
archive from the first fresh run, including its prompts and Pydantic
schemas. The run identity schema is version 1. The effective Azure
routing fingerprint remained
`f27d96559f0177904ff26d1ee7c8892df3aa2f130804bd09e2f2d6ea96129cb3`.
The lockfile SHA-256 is
`8a575eb03917b0f85ef8ac0fc699c87347e638ecf08afc96fed5d60b6699da23`.
Both runs used Click `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`.

The confirmation used one six-proposal round and a six-candidate cap.
The 19 remaining attempts covered the 16-call preflight floor. Two
full rounds would require 24 discovery calls alone. The seven already
accepted proposals and their independent decisions were copied to
separate exclusion-only inputs. The factory was not supplied with any
candidate to execute, prior requirements, tests, patch, or probe.
Both attempts were recorded in separate threads in the same SQLite
database.

```bash
set -o pipefail
export UV_CACHE_DIR=/tmp/reliability-uv LLM_PROVIDER=azure_openai
export TASK_FACTORY_MODEL_ROUTING_FILE=configs/model-routing.example.toml
export TASK_FACTORY_CAPTURE_MODEL_OUTPUT=1
root=workspace/reliability-runs
args=()
for i in {1..7}; do args+=(--discovery-exclude "$root/confirmation-exclusions/$i"); done
uv run --env-file .env task-factory generate --count 1 --pool-size 6 \
  --candidate-budget 6 --discovery-rounds 1 --model-budget 19 --max-repairs 2 \
  --run-output "$root" \
  --checkpoint "$root/b488421c9833495eb5a7aaea180362c6/checkpoints.sqlite" \
  "${args[@]}" 2>&1 | tee "$root/independent-confirmation-transcript.log"
```

Run `bb15167323a04d82afa6b7bfc03b2df4` ended at
`candidate_budget_exhausted` with 0/1 accepted. The discovery stage
returned six structurally valid proposals and six independent
reviews. All six were rejected. No requirements, test, solution,
recovery, packaging, or Harbor stage ran. No runtime intervention
occurred.

| Candidate | Terminal review evidence and offline finding |
| --- | --- |
| 001 ParameterSource.is_explicit | Both snapshots document the same explicit/default classification using the enum ordering. This is a behavioral equivalence rejection, regardless of the proposed property name. |
| 002 Explicit callable type names | Both constructors demonstrate the existing eager name lookup. The reviewer could not rule out an alternative type construction route. This does not establish equivalence. |
| 003 ClickException exit code | Constructor shown, but the exception-to-exit path and subclass default were incomplete. The reviewer also identified that the proposed checks did not cover zero although the proposal disclaimed a range restriction. |
| 004 StringIO runner input | Review excerpts missed input preparation and binary-reader lookup and lacked an upstream source citation. Pinned `make_input_stream` shows the relevant distinction: readers go through binary discovery; strings are encoded directly. |
| 005 Registered command names | Review excerpts omitted Group registration and lookup. The pinned direct registry is available, and the review independently identified that the proposed checks did not catch equality-based matching or unwanted resolution calls. |
| 006 StrictText | The review lacked the relevant converter and default-handling bodies. Pinned STRING decodes or coerces; UNPROCESSED simply returns the input. The quoted evidence still did not establish the absence of an equivalent upstream API. |

These are bounded candidate rejections rather than a failed test or
Harbor trial. The run exposes a discovery/evidence retrieval limit.
There was no detected infrastructure or accounting failure. The reviewed
implementation was preserved; no second run or architecture change
followed.

| Metric | First fresh run | Independent confirmation |
| --- | ---: | ---: |
| Configured maximum rounds / actual rounds | 2 / 1 | 1 / 1 |
| Proposals / novelty approvals | 6 / 1 | 6 / 0 |
| Sol / mini requests | 16 / 1 | 12 / 0 |
| Input / output tokens | 60,857 / 19,135 | 50,438 / 7,562 |
| Cached input / reasoning output tokens | 6,608 / 10,238 | 5,240 / 2,553 |
| Model request latency | 322.119 s | 195.293 s |
| Elapsed to terminal result | 416.679 s | 210.599 s |
| Recovery | Mini coverage mapping correction | None reached |
| Feature / compatibility / regression cases | 11 / 4 / 2,459 | Not reached |
| Official Harbor NOP / Oracle | 0.0 / 1.0 | Not run |
| Accepted tasks / runtime interventions | 1 / 0 | 0 / 0 |

Observed acceptance was **1 of 2** fresh executions on the verified
implementation. Earlier failures involved development versions and are
reported above. Neither the 1-of-2 observation nor differences in routing
usage establish a reliability rate or model cost advantage. The
confirmation consumed 12 attempts, leaving 7 at 249/256. Another
six-proposal run would need at least 9 additional authorized attempts
to meet the 16-call preflight floor, or 12 additional attempts to repeat
the 19-call allowance. No further live execution was started.

The original 724 export hashes and both previously validated experimental
package inventories matched. Factory verification passed with 258 tests,
Ruff lint and formatting, and `git diff --check`. The original tag
remains at `e55d149` and the pinned Click checkout is clean.

- Confirmation summary (development history)
- Proposals (development history)
- Independent novelty reviews (development history)
- Confirmation transcript (development history)

## Evidence-first discovery optimization

The confirmation postmortem above is the per-candidate root-cause record.
Candidate 001 was confirmed equivalent to Click's documented rank test.
Candidates 002–006 had unresolved equivalence, with specific missing
source on candidates 003–006 and observed testability defects on 003
and 005. None of those uncertain results proves a feature was novel or
deserved approval. The saved excerpts and structured decisions were
available. The original outbound request bytes were not archived
separately from their construction inputs.

The original engine paid for six reviews before using even the first
approval. It also recovered a review prefix only after the last draft
had been saved. Proposal prompts now label source excerpts with IDs and
commit provenance and request an evidence-backed observable difference.
Independent review adds bounded executable definitions matched to the
proposal's existing-behavior text and source identifiers, with overloads
excluded. A proposal that merely repeats its current-behavior statement
fails deterministic screening. No new model routing policy was added.

An independently reviewed candidate now reaches the unchanged downstream
stages immediately. The candidate review is stored separately from the
immutable pool receipt. The six-proposal minimum remains an implementation
contract; judging requirements call for validated novel tasks and do
not require six paid reviews before downstream work. A versioned,
atomically updated partial draft prefix avoids repeating persisted
proposals. A first review receipt supports recovery before a possible
follow-up. The follow-up is offered only when a named evidence gap
adds an actual excerpt, no suitability or confirmed-equivalence blocker
exists, and budget permits. Otherwise the rejection remains terminal for
that candidate. There is no automatic upgrade to approval.

Offline replay of all twelve decisions from the independent confirmation
and the prior successful one-round execution preserved their saved
dispositions under citation validation. Both pinned and upstream evidence
now include the missing binary-reader branch for StringIO and both
conversion bodies for StrictText. The graph fixture stops after the
first approval and leaves five reviews unused. That verifies scheduling
and potential call avoidance. It does not measure live savings. A fault
injection during proposal generation verifies prefix recovery without
regenerating the saved drafts, and cached novelty decisions are reused.

### Focused live results and next verification

The evaluation selected the two confirmation rejections with
unconfirmed current behavior, a concrete input or converter body
missing from the evidence, and no recorded testability objection:
StringIO input and StrictText. It reused the historical proposal and the
same seven exclusions for each independent review. The shared ledger
records three GPT-6.2 Sol medium requests under
`focused-discovery-evidence-02`. One ended in a connection timeout.
Both returned assessments passed structured validation. The recorded
latency was 148.048 seconds, with 12,694 input and 1,050 output tokens.
Azure reported no cached input and 375 reasoning tokens within output.
The evidence addition increased successful input tokens for these
two reviews compared with their saved originals. No deployment cost
is established.

| Proposal | Prior outcome | Focused outcome |
| --- | --- | --- |
| StringIO input | Behavior unconfirmed, equivalence uncertain and no cited upstream source | Approved. The reviewer cited the binary-reader rejection and plain-string encoding branches in both revisions. The rest of the task lifecycle remains unevaluated. |
| StrictText | Behavior unconfirmed and equivalence uncertain | Behavior confirmed by decode and passthrough citations in both revisions. Rejected because alternative strict-validation paths remain unresolved. |

No new proposal or implementation was generated in this focused
experiment. The existing economy route was not used. Its prior
coverage-metadata success does not justify assigning independent
novelty reasoning to it. These two reviews establish a resolved
historical gap and continued uncertainty on a second case. They do
not estimate fresh acceptance probability.

The ledger is **252/256**, with four authorized attempts remaining.
The minimum six-proposal preflight is now eleven attempts, requiring
seven additional authorized requests. To fund all six first reviews
and four downstream operations requires sixteen. A one-round plan
with nineteen calls leaves three contingency requests over that
sixteen-attempt path, requiring fifteen additional attempts. This cap
cannot cover a supplemental review for every candidate plus repairs.
Stop once accepted or when the budget guard prevents further work.
No further live generation was started.

After separate authorization, a one-round comparison can be run with:

```bash
export UV_CACHE_DIR=/tmp/reliability-uv LLM_PROVIDER=azure_openai
export TASK_FACTORY_MODEL_ROUTING_FILE=configs/model-routing.example.toml
root=workspace/reliability-runs
args=()
for i in {1..7}; do args+=(--discovery-exclude "$root/confirmation-exclusions/$i"); done
uv run --env-file .env task-factory generate --count 1 --pool-size 6 \
  --candidate-budget 6 --discovery-rounds 1 --model-budget 19 --max-repairs 2 \
  --run-output "$root" \
  --checkpoint "$root/b488421c9833495eb5a7aaea180362c6/checkpoints.sqlite" \
  "${args[@]}"
```

Remaining gaps include semantic equivalence beyond bounded excerpts,
unverified live behavior of the new scheduling and draft prompts, and
the interruption window after a provider charges a request but before
its response is committed. In that window the attempt remains charged
against the ledger. The factory does not regenerate published drafts or
rerun persisted initial reviews.

- Focused StringIO evidence (development history)
- Focused StrictText evidence (development history)
- Focused ledger metrics (development history)

Final offline verification passed with 260 tests, uv sync, Ruff lint
and format and git diff --check. All 724 frozen export hashes and all
seven accepted package digests matched. The pinned checkout was clean
and all 41 successful runtime snapshot files still match commit
`22f4c36`; the archive and original submission tag were preserved.

## Final fresh verification of incremental discovery

The optimized runtime was frozen before launch as a working-tree
snapshot based on commit `22f4c368044879b8f7ffcbc19e13e970100dd735`.
The optimization was uncommitted. The snapshot manifest (development history)
records every runtime and test file hash, prompt and Pydantic schema
source hashes, run identity and pool format version 1, and the prior
package digests. The archive SHA-256 is
`57b2f3277b580f39d770a2e7ac411449da94fca212fe6050c327cabc5dca6a34`.
The lockfile SHA-256 is
`8a575eb03917b0f85ef8ac0fc699c87347e638ecf08afc96fed5d60b6699da23`.
The repository remained at
`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`. The effective routing
fingerprint was
`f27d96559f0177904ff26d1ee7c8892df3aa2f130804bd09e2f2d6ea96129cb3`.
Sol medium handled proposals, novelty, requirements and test quality.
GPT-5 mini medium handled metadata repair. The Sol high solution route
was configured and remained unused.

```bash
set -o pipefail
export UV_CACHE_DIR=/tmp/reliability-uv LLM_PROVIDER=azure_openai
export TASK_FACTORY_MODEL_ROUTING_FILE=configs/model-routing.example.toml
export TASK_FACTORY_CAPTURE_MODEL_OUTPUT=1
root=workspace/reliability-runs
args=()
for i in {1..7}; do args+=(--discovery-exclude "$root/confirmation-exclusions/$i"); done
uv run --env-file .env task-factory generate --count 1 --pool-size 6 \
  --candidate-budget 6 --discovery-rounds 1 --model-budget 19 --max-repairs 2 \
  --run-output "$root" \
  --checkpoint "$root/b488421c9833495eb5a7aaea180362c6/checkpoints.sqlite" \
  "${args[@]}" 2>&1 | tee "$root/optimized-fresh-verification-transcript.log"
```

Run `6825e602d1324cc4bc2a6f8c7409dc3a` ended partial with 0/1
accepted and `insufficient_model_budget_for_discovery_and_candidate`.
It generated six fresh proposals after a single ReadTimeout retry.
Four passed deterministic screening and received initial reviews.
There were no deterministic screen rejections, confirmed equivalent
proposals, or follow-up reviews. The first two reviews identified
unresolved equivalence without a named gap that yielded new evidence.
The third candidate, a per-instance `ClickException` exit code, passed
independent novelty review. Some ideas resembled earlier rejected or
focused proposals, but no saved candidate artifact was passed into
generation. Requirements and tests were generated live.

At first approval, 10 attempts had been charged and nine remained.
Candidates 004–006 were still unreviewed at that point. The scheduler
entered requirements immediately and later picked candidate 004
after candidate 003 failed. Candidate 004's StringIO proposal was
rejected because post-call offsets do not establish that a stream
never moved during conversion. Both reviewers had confirmed the
legacy input behavior. Candidates 005 and 006 remained unreviewed
at termination. Spending one of the final four calls on novelty
could leave fewer than four downstream calls, so the guard stopped.
There were no interventions.

The direct failure was coverage metadata in test quality. The existing
validator requires an approved baseline-pass test to appear at most
once in the compatibility list. The original review supplied four
entries for `test_legacy_standalone_exit_codes_and_diagnostics`,
which was correctly marked baseline-pass. The economy-model repair
again returned four entries for the same test. The three duplicate
entries triggered the generic classification message. The independent
assertions check two exit codes and two output conditions. A verifier
can preserve those assertions while presenting one valid coverage
entry. This is a bounded model-generated metadata defect compounded
by a diagnostic and prompt that did not clearly name the uniqueness
invariant. It is not evidence of an invalid fixture, a solution
failure, or an infrastructure failure. No code change was made after
the run. Semantic approval, Docker baseline, automatic test recovery,
solution generation, packaging and official Harbor did not complete
for this candidate. No new task or rewards were recorded.

| Fresh execution | Proposals / reviews / approved | Calls before downstream | Total calls | Accepted |
| --- | ---: | ---: | ---: | ---: |
| Original scheduler, shell-completion stream | 6 / 6 / 1 | 12 | 17 | 1 |
| Original scheduler, independent confirmation | 6 / 6 / 0 | No downstream | 12 | 0 |
| Incremental scheduler, optimized verification | 6 / 4 / 1 | 10 | 15 | 0 |

This verifies live review deferral and later candidate selection.
It does not establish fresh acceptance on the optimized version or
a measured cost saving. The first run and latest run had different
candidates and terminal stages. If development continues, a small
offline replay of the duplicate metadata case with explicit uniqueness
diagnostics is justified before any further live budget. A broad
architecture rewrite is not warranted by this result.

The shared ledger records 15 attempts: 14 Sol medium (one timeout)
and one GPT-5 mini medium. Total elapsed time was 349.797 seconds,
with 341.743 seconds of request latency. Reported usage was 58,609
input and 15,344 output tokens, including 8,388 cached input and
7,064 reasoning tokens. Cumulative controlled usage is 267/271 and
four attempts remain. No additional run was started.

- Run summary (development history)
- Terminal transcript (development history)
- Test-quality evidence (development history)

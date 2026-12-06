# Technical report

## Objective and design

The factory produces inspectable feature-development tasks from a single
clean repository state. Each task specifies observable behavior, has tests
that demonstrate its absence at baseline, and supplies a patch whose success
can be measured independently. Click is an approved starter with a mature
pytest suite, small public APIs, and several behavioral domains across CLI
parsing, context, completion, output, and formatting.

Python and uv provide a locked environment and CLI. LangGraph coordinates
state and recovery. Pydantic validates model outputs. The OpenAI SDK, HTTPX,
and Azure OpenAI GPT-5 mini and GPT-6.2 Sol provided structured generation in recorded runs.
Tools used include Codex for engineering and controlled debugging, Git for
pinning and worktrees, Docker and pytest for isolated verification, Harbor
0.25.0 for official evaluation, SQLite for checkpoints, and Ruff for lint and
format checks. Phase 11 used pypdf to read the participant guide. No model calls
were made during the submission audit.

## Pipeline and isolation

The [architecture](architecture.md) describes the compiled workflow.
Source retrieval indexes Python definitions, docs, and tests. Discovery
uses bounded repository excerpts. Novelty review compares against pinned
source and saved upstream snapshots, checks cited evidence, and screens
for realistic observable behavior. Feature overlap is checked against
earlier accepted candidates. Upstream absence is grounded in the stored
snapshots and is not an exhaustive proof across future revisions.

The model writes requirements and prepares feature and compatibility
tests. Semantic quality review is paired with deterministic coverage and
test-expectation gates. Authorized repair scopes and transactional source
editing limit incidental changes. Docker verifies the unchanged baseline
before solution generation. The solution uses exact edit anchors and
undergoes a fresh worktree replay. Harbor packages include the requirements,
reference patch, tests, scoring verifier, build recipe and pin. Original
regression failures force zero reward. Otherwise the reward is the fraction
of feature tests passing. Invalid execution is recorded separately from
behavioral failure. Compatibility tests must also pass for acceptance.

No generated code was manually substituted for a reference implementation.
The five selected tasks were produced using automated factory components,
including artifact recovery. Human-directed engineering inspected logs,
repaired generic gates and prompts, selected evidence-backed recovery paths,
and corrected an unambiguous encoding typo in a versioned instruction.
An earlier runtime accepted one fresh task without intervention. The evidence does not establish unattended five-task generation or fresh acceptance under the optimized scheduler.

## Results and resource accounting

See [the five-task matrix](results.md). All selected packages achieved NOP
0.0 and Oracle 1.0 and reproduced their outcomes. Per-task elapsed Harbor
time, execution attempts and available token usage are included in the
export evidence. The original submission validation campaign ended at 110 controlled requests. Subsequent reliability experiments brought the cumulative controlled ledger to 267/271 attempts, including counted failed requests and retries. Earlier development calls are outside that total. The final recovery continuation recorded 15 attempts with 44,630
prompt and 26,110 completion tokens reported. Token counts for failures
without provider usage are unavailable.

Mutation operators change selected source expressions in isolated worktrees.
The denominator includes valid mutants with conclusive outcomes. Timeouts,
invalid and inconclusive results remain visible outside that denominator.
Five independent repeats checked outcomes for the actual selected versions.

## Engineering failures and corrections

| Observed failure | Cause and implemented correction | Evidence and remaining limit |
| --- | --- | --- |
| Invalid structured replies | Output fields exceeded schema bounds. Prompts now include limits and bounded schema-aware retry feedback. | Progress records finish reasons and field diagnostics. Invalid outputs remain possible. |
| Request timeouts and TLS failure | Large operations hit transport deadlines. A separate connectivity incident failed TLS even after TCP connected. Per-operation timeouts and bounded retry accounting were added. External connectivity was restored separately. | Progress records timeout and TLS probes. Azure 408 and connectivity failures still occur. |
| Missing compatibility coverage | An existing test was unmapped or an omitted option was not recognized as exercising the default. Scoped metadata repair and an omitted-option check now require a matching callable and criterion. | Recovery evidence and regression tests. Semantic checks can still reject ambiguous mappings. |
| Negative tests masked absent APIs | Broad exception assertions could pass before the intended API existed. Generation and review now require observable valid-path evidence. | Alias recovery failure was retained and excluded. |
| Tautological assertions and unauthorized edits | Some assertions compared values to themselves. Some repair responses rewrote unrelated tests. The factory checks meaningful assertions and exact targeted scope. | Saved help and alias repair failures, unit checks. Repairs still may be rejected. |
| Wrong baseline assumptions | The preserve-newlines proposal described behavior the pinned repository already supplied. Baseline evidence led to rejection. | Fresh-run evidence in progress. Source grounding remains bounded. |
| Wrapping regressions | A patch introduced extra spaces before newlines and failed existing help formatting. The selected patch preserves original wrapper options. | Earlier compatibility failure and seven regression failures; selected fresh replay passed. |
| Patch mismatches and shadowing | Generated anchors changed docstring escaping or layout. A later duplicate definition shadowed the original. Exact-anchor checks, saved edit responses and a shadowing guard reject these cases. | Failure history identifies the excluded shadowing package. Final wrapping patch contains two additions. |
| Literal NUL in decoding instruction | Garbled text contradicted the same criterion's explicit Unicode value and example. The corrected instruction was versioned and revalidated with byte-identical tests and patch. | Selected and original versions are preserved. |
| Mutant survivors and depth cleanup timeout | Wrapping tests miss incorrect defaults. A depth assertion could precede release of a waiting worker. A fresh-thread assertion now catches the missing-stack mutant. The bounded-cleanup revision failed baseline exception expectations. | Mutation reports and rejected revision evidence. Timeout remains documented for the selected depth task. |

## Security and remaining work

Credentials are supplied locally through environment settings. The export
uses an allowlist, excludes credentials and checkpoints, and includes an
integrity manifest. Docker build contexts exclude hidden tests and solution
files. Shared verifier execution remains a static Harbor lint finding.

Future improvements include broadening default-path test coverage, repairing
concurrency cleanup without changing expected baseline failures, evaluating
a separate verifier sandbox, and confirming fresh acceptance on the optimized scheduler.
The current five packages and repeated Harbor evidence provide an inspectable
submission set. The required video remains to be recorded.

## Autonomous reliability and model routing

Discovery creates a six-proposal pool with pinned evidence IDs. The
optimized graph reviews on demand, stores immutable decisions and starts
downstream work immediately after approval. Proposal prefixes and SQLite
operation receipts support resumption. Requests are reserved before
execution, including retries and timeouts. Sol medium handles proposals,
novelty, requirements and test quality, mini handles coverage metadata
repair, and Sol high handles solution edits. The original single-model
configuration remains supported.

An offline recorded-response replay inferred a legacy probe, verified a
test expectation defect on pinned Click, repaired only the authorized
assertion and passed official Harbor without Azure. A separately
validated focused recovery changed click.confirm retry diagnostics.
A prior fresh unattended run generated a shell completion output-stream
task and passed NOP 0.0 and Oracle 1.0 in 17 requests. Both experimental
packages remain separate from the five submission tasks. The optimized
verification advanced its third candidate after 10 calls and stopped at
15 with two reviews unused. Duplicate compatibility metadata stopped the
approved ClickException candidate before Docker. The recorded suite still
contains its original assertions. No release correction or new generation
was performed. See the [release evidence guide](release.md).

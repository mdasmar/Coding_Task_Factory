# Recorded Track 1 results

All selected tasks start at Click 8.5.1,
`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`. The audit matched each selected
package checksum to its Harbor 0.25.0 trials and repeat trials.

| Task and domain | NOP / Oracle | Feature passes NOP → Oracle | Compatibility in each | Original outcomes in each | Feature kills / valid mutants | Repeat |
| --- | --- | --- | --- | --- | --- | --- |
| CompletionItem.score · CLI completion | 0.0 / 1.0 | 0/1 → 1/1 | 1/1 | 2459/2459 | 2/2 | Matched |
| pass_obj_attr · context decorators | 0.0 / 1.0 | 0/7 → 7/7 | 1/1 | 2459/2459 | 3/3 | Matched |
| get_current_context_depth · context stack introspection | 0.0 / 1.0 | 0/6 → 6/6 | 1/1 | 2459/2459 | 1/1 | Matched |
| Configurable make_str · bytes decoding | 0.0 / 1.0 | 0/4 → 4/4 | 2/2 | 2459/2459 | 1/1 | Matched |
| break_long_words · text layout | 0.0 / 1.0 | 0/3 → 3/3 | 2/2 | 2459/2459 | 1/3 | Matched |

The five suites have 21 required feature and 7 generated compatibility
tests in total. Each original regression run matches 25 expected skips and
xfails. Harbor repeated the test-level outcomes as well as the rewards.

Eight feature kills out of ten valid mutants give an **80% feature
mutation detection rate**. Across 15 attempts, two valid mutants survived,
four attempts were inconclusive, and one timed out. Forcing long words to
remain intact and switching the default flag to false both survived. The
context-depth timeout was caused by a failing assertion preventing worker
release before an unbounded join. The selected depth revision catches the
missing-stack fallback mutant. A later revision bounded the cleanup, but
failed the expected baseline exception checks and was excluded.

Harbor's default static lint reports `shared-verifier` for every package.
These packages use the shared agent sandbox for verification. Hidden tests
and reference patches are absent from the initial Docker build context.
The verifier receives its materials at evaluation time with networking
disabled. The finding is a sandbox-hardening limitation and the packages
were left unchanged. Official NOP and Oracle trial acceptance is recorded
separately.

In the clean export, use `submission_manifest.json` to locate each
package and its original validation, repeat, and mutation evidence.
The development originals remain under
`reports/local/phase10-qa-66w6h2vu/phase10-final-collection-zwg2f13m/`.

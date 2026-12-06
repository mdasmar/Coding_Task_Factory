# Phase 11 recovery checklist

The workspace resumed clean on `master` at `c0693e6` (Saving files before
restarting terminal), following the five-task validation commit
`d72ce9c`. The index was empty and the pinned Click checkout was clean.
The inspected export already contained all 723 previously indexed files,
and every original checksum matched. The earlier smaller staging copy
was incomplete and remains outside the final submission. No generated
archive was found or required by the participant guide.

The last confirmed operation before interruption was the successful
allowlisted copy and scan of the final export. The recorded unsuccessful
smoke command ran from that export with a fresh temporary
`UV_PROJECT_ENVIRONMENT` and started with `uv sync --locked`, followed by
CLI help and an integrity script gated by `&&`. The recorded status-2
failure was DNS resolution at files.pythonhosted.org while fetching
`xxhash==4.1.0`. The later escalated retry had no recorded completion
before interruption. A new network-enabled retry reached dependency
download but timed out fetching `charset-normalizer==3.5.3`. These were
dependency-fetch failures. Export copying and checksums had completed.

| Phase 11 step | Expected deliverable | Existing artifact path | Actual verification performed | Status | Remaining action |
| --- | --- | --- | --- | --- | --- |
| 1 | Official compliance matrix | [Compliance](submission_compliance.md) | Compared to the original local PDF extraction | COMPLETE | Confirm any separate event instructions |
| 2 and 8 | Selected packages and QA | `tasks/`, `evidence/`, [results](results.md) | Matched package and repeat evidence digests, checked each patch on clean pinned HEAD, parsed official evidence and verified test counts | COMPLETE | Shared-verifier lint finding documented |
| 3 and 11 | Clean export and manifest | `reports/local/submission-track1-final/` | Verified inventory, JSON, TOML, Markdown, local links and credential signatures | COMPLETE | None |
| 4–7 | README, diagram, technical explanation and failure analysis | [README](../README.md), [architecture](architecture.md), [technical report](technical_report.md) | Reviewed commands and evidence; restored the required baseline Docker build command | COMPLETE | None |
| 9 | Reproduction instructions | [Guide](reproducibility.md) | Checked CLI help and baseline image prerequisite | COMPLETE | Historical QA and recovery commands resolve original provenance paths |
| 10 | Demonstration script | [Walkthrough](demo_script.md) | Checked exported package and report paths | COMPLETE | None for script |
| 10 | Mandatory walkthrough video | Participant recording | No video artifact present | PENDING | Record and review the video before submission |
| 12 | Factory verification and export smoke | [Progress](progress.md) | Ran uv sync, 238 tests, Ruff and Git checks; launched the exported CLI and reran all 238 tests against exported source using installed dependencies | COMPLETE | None for offline smoke |
| 12 | Fresh-environment locked dependency install | Export `uv.lock` | Network-enabled retry failed downloading a locked wheel | BLOCKED | Retry `uv sync --locked` on a connection that reaches PyPI file hosting |

No Harbor trials were repeated during recovery and no model requests were made.

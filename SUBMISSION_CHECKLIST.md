# Submission checklist

| Deliverable | Status |
| --- | --- |
| Factory, configuration, lockfile, tests and setup instructions | Included |
| Five pinned Harbor task packages | Verified against original export |
| Official NOP 0.0 and Oracle 1.0 | Verified in preserved trials and all ten fresh copied-task trials |
| Metrics, failure history, mutation and repeatability evidence | Included in validation |
| End-to-end video | Pending user recording and upload |
| Separate portal requirements | Pending user verification |

See [compliance](docs/submission_compliance.md) and [walkthrough](demo/WALKTHROUGH.md).


## Locked environment sign-off

The submitter ran `uv sync --locked` in the standalone folder with Python
3.12.16. uv resolved 52 packages and checked 50. The locked test run passed
all 260 tests in 24.85 seconds. Ruff passed on `src tests` and reported 52
formatted files. Published checksums returned exit code 0. This verifies
synchronization of the submission environment. A fresh registry-backed
installation in an empty environment has not been independently verified.

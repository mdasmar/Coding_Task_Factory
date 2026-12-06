# Release and evidence guide

The standalone release exports the current optimized factory, all factory
tests, locked dependencies, safe configuration, and exactly five primary
sample tasks. It preserves accepted task files byte for byte. Historical
run paths are labels for provenance. The clean factory and packaged tasks
run without those paths or any SQLite ledger from the development machine.

- `sample_tasks/` contains the five primary task directories and their package IDs.
- `validation/original/` contains saved official runs, repeatability outcomes,
  mutation records, proposal evidence, and relevant failure history.
- `validation/experiments/` contains curated records for focused recovery,
  fresh acceptance on the previous runtime, and the optimized scheduler's failure.
- `validation/release/` contains release checks and any copied-task Harbor reruns.
- `manifest.json` maps the five tasks to their digests and evidence.
- `SHA256SUMS` covers all published files except itself. Verify it before
  creating local runtime state with `sha256sum -c SHA256SUMS`.

Initial dependency, image and repository downloads may require network
access. The packaged verifier runs tests without requiring credentials
or network access. Validate the packages without an LLM using the
[reproducibility guide](reproducibility.md).

Harbor's shared-verifier lint finding means the verifier executes in
the checkout modified by the agent. The package build context includes
neither hidden tests nor the reference solution. Switching only the
environment flag to separate mode would stop evaluating the agent's
modifications. A separate verifier needs a validated artifact handoff.
The guide does not make this optional lint profile a required gate.


## Locked environment sign-off

The submitter ran `uv sync --locked` in the standalone folder with Python
3.12.16. uv resolved 52 packages and checked 50. The locked test run passed
all 260 tests in 24.85 seconds. Ruff passed on `src tests` and reported 52
formatted files. Published checksums returned exit code 0. This verifies
synchronization of the submission environment. A fresh registry-backed
installation in an empty environment has not been independently verified.

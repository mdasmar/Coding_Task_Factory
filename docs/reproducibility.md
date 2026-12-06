# Reproducibility

Run these commands from the factory root. Use Python 3.12, Git, uv and a
running Docker daemon. Harbor 0.25.0 is the exact version used for the
saved evidence. Factory libraries are locked in `uv.lock`. Task dependency
pins and image digests are visible in each environment Dockerfile.

```sh
uv sync --locked
uv tool install 'harbor==0.25.0'
harbor --version
docker info
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

In the development checkout, also run `git diff --check`. The clean export
does not include Git history. Network access is needed for the initial Click
clone and image and dependency downloads. The tests run with networking
disabled. The Click 8.5.1 pin is
`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`.

## A — Run the five accepted packages without an LLM

Use the exported `sample_tasks/` directory, or set `TASKS` to the development
collection's `tasks/` directory. This runs new official Harbor trials and
leaves the recorded submission evidence intact.

```sh
uv run task-factory prepare
TASKS=sample_tasks
for metadata in "$TASKS"/*/*/task.toml; do
  test -f "$metadata" || exit 1
  task=${metadata%/task.toml}
  uv run task-factory validate-task --task-dir "$task" \
    --validation-output workspace/reproduced-validations \
    --validation-timeout 600 --cleanup-containers || exit 1
done
```

Expected rewards are NOP 0.0 and Oracle 1.0. Compare counts and per-test
outcomes with `validation/original/<stable-id>/validation/` and the results summary.
`harbor lint` reports a shared-verifier finding on each package. The
[results](results.md) explain its relationship to the saved evidence.

The following commands use original artifact paths recorded in the
**development checkout**. The exported evidence has a relative index for
inspection and direct validation. Historical QA and recovery commands
resolve the original provenance chain, so run these commands where that
chain is available.

```sh
COLLECTION=reports/local/phase10-qa-66w6h2vu/phase10-final-collection-zwg2f13m
uv run task-factory mutate --tasks-dir "$COLLECTION" --mutants 3 \
  --qa-timeout 3600 --qa-output workspace/reproduced-quality
uv run task-factory repeat-validate --tasks-dir "$COLLECTION" \
  --qa-timeout 3600 --qa-output workspace/reproduced-quality
uv run task-factory report --run-id RUN_ID --qa-output workspace/reproduced-quality
```

`report` assembles a collection from the named run's accepted records.
A one-candidate run yields a partial collection. The submission manifest
combines accepted versions from multiple runs. Repeatability checks existing
packages. Regeneration of model-produced artifacts is stochastic.

## B — Generate new tasks on an authorized deployment

Create an ignored `.env` using the placeholders in the README and
`.env.example`. The release uses no model calls. Use your own
authorized budget to run the model commands below.

```sh
uv run task-factory prepare
docker build -t task-factory-click-baseline:py312 - < docker/baseline.Dockerfile
uv run task-factory baseline
uv run --env-file .env task-factory generate --count 1 --model-budget 24
uv run task-factory status --run-id RUN_ID
uv run --env-file .env task-factory resume --run-id RUN_ID
```

For a compatible saved candidate, launch a new recovery run with the
original discovery and verified Phase 5 directories.

```sh
uv run --env-file .env task-factory generate --count 1 \
  --candidate-budget 1 --discovery-rounds 0 --model-budget 12 \
  --discovery-dir PATH_TO_DISCOVERY --phase5-dir PATH_TO_PHASE5
```

A pending checkpoint can be resumed in its original workspace. A finalized
partial run preserves its artifacts and needs a new recovery run.
The run summary, stage outputs, and validation reports record what was
generated, reused, rejected, or accepted. An earlier runtime accepted one fresh unattended task. The optimized scheduler has demonstrated live deferral, but fresh acceptance on it remains unverified.


## Locked environment sign-off

The submitter ran `uv sync --locked` in the standalone folder with Python
3.12.16. uv resolved 52 packages and checked 50. The locked test run passed
all 260 tests in 24.85 seconds. Ruff passed on `src tests` and reported 52
formatted files. Published checksums returned exit code 0. This verifies
synchronization of the submission environment. A fresh registry-backed
installation in an empty environment has not been independently verified.

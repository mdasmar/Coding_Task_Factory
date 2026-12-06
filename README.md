# Coding Task Factory

An Innodata AI Hackathon Track 1 project that turns a pinned Click checkout
into feature-development tasks with instructions, tests, reference patches,
and Harbor evidence. The challenge is to generate distinct, realistic
features and demonstrate both that the stock repository lacks them and that
each solution preserves existing behavior.

The factory uses Python 3.12, uv, LangGraph, Pydantic, Git, Docker, pytest,
and Harbor 0.25.x. Recorded generation used Azure OpenAI GPT-5 mini and GPT-6.2 Sol. Repository-grounded review, structured repairs, and checkpoint
recovery are integrated with deterministic execution and scoring.

```mermaid
flowchart LR
  A[Pinned Click checkout] --> B[Discover and review on demand]
  B --> C[Instructions and tests]
  C --> D[Docker baseline]
  D --> E[Solution and fresh patch replay]
  E --> F[Harbor NOP and Oracle]
  F --> G[Mutation and repeatability reports]
```

See the [compiled graph and routing](docs/architecture.md) and
[technical report](docs/technical_report.md).

## Setup

Install Git, uv, Python 3.12, and Docker. Start Docker and install Harbor.
Initial dependency and image downloads require network access.

```sh
uv sync --locked
uv tool install 'harbor==0.25.0'
harbor --version
docker info
uv run pytest
```

The pinned Click 8.5.1 commit is
`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`. Tasks include Click's BSD-3-Clause
license metadata and the export supplies its license text. This checkout
does not declare a separate license for the factory source.

## Use the factory

Deterministic validation of existing packages needs no model credentials.
Use `validate-task`, `mutate`, and `repeat-validate` as shown in the
[reproducibility guide](docs/reproducibility.md).

For new generation on your own authorized deployment, copy the placeholder
settings from `.env.example` to an ignored local `.env`. Set
`LLM_PROVIDER=azure_openai`, `AZURE_OPENAI_ENDPOINT` to your Azure resource's
HTTPS URL, `AZURE_OPENAI_DEPLOYMENT` to the deployment name, and
`AZURE_OPENAI_API_KEY` to its key. Keep credentials local.

```sh
uv run task-factory prepare
docker build -t task-factory-click-baseline:py312 - < docker/baseline.Dockerfile
uv run task-factory baseline
uv run --env-file .env task-factory generate --count 1 --model-budget 24
uv run task-factory status --run-id RUN_ID
uv run --env-file .env task-factory resume --run-id RUN_ID
```

Use `generate --discovery-dir PATH --phase5-dir PATH --discovery-rounds 0`
to recover a candidate from compatible artifacts. The reproducibility guide
shows the complete commands and prerequisites. Resume applies to interrupted
runs with pending graph nodes. A finalized partial run needs a new recovery run.

## Layout and evidence

- `src/task_factory/` contains the pipeline and CLI. `tests/` contains factory tests.
- `configs/` and `docker/` contain the repository pin and baseline template.
- `workspace/` stores local checkpoints and intermediate runs. Local runtime state stays in the development checkout.
- `sample_tasks/` and `validation/` contain the five primary packages and their evidence in the standalone release.
- `docs/` explains setup, architecture, evidence, and release history. Start with the [documentation index](docs/index.md).

The five tasks cover score-based shell completion ordering, nearest-context
attribute injection, context depth, byte decoding, and long-word wrapping.
All five achieved NOP 0.0 and Oracle 1.0 on Harbor 0.25.0 and reproduced
their recorded outcomes. The selected suites comprise 21 feature tests and
7 compatibility tests. See the [results](docs/results.md) and
[submission checklist](docs/submission_compliance.md).

One earlier fresh unattended run passed official Harbor validation. The optimized scheduler deferred reviews and advanced candidates live, but its verification ended before Docker baseline. Independent fresh repeatability and unattended five-task generation remain unverified. Mutation evidence has known coverage and cleanup gaps.
The [walkthrough script](docs/demo_script.md) explains how to present the
recorded pipeline without using live model credits.

### Operation-level model routing

Single-model commands keep their existing settings unless routing is configured.
Copy or reference `configs/model-routing.example.toml` and use the actual
Azure **deployment aliases** from your resource. The shared Azure endpoint and
key are inherited from the usual environment configuration.

```sh
export TASK_FACTORY_MODEL_ROUTING_FILE=configs/model-routing.example.toml
export TASK_FACTORY_PROFILE_ECONOMY_MODEL='your-mini-deployment'
export TASK_FACTORY_PROFILE_STRONG_MODEL='your-sol-deployment'
export TASK_FACTORY_PROFILE_SOLUTION_MODEL='your-sol-deployment'
uv run --env-file .env task-factory generate --count 1 --pool-size 6 \
  --candidate-budget 6 --discovery-rounds 1 --model-budget 30 \
  --run-output workspace/reliability-runs
```

Profiles and routes can also be defined directly in `configs/factory.toml`.
An external routing file replaces those two tables. Profile environment values
override TOML profile fields. For separate Azure resources, override
`TASK_FACTORY_PROFILE_<NAME>_AZURE_ENDPOINT` and set the corresponding
`TASK_FACTORY_PROFILE_<NAME>_API_KEY` in the environment. Profile credentials
must never appear in TOML. Unassigned operations use the normal configuration.

The example routes proposals, novelty, requirements, generation and semantic
review to Sol at medium effort. Metadata repair uses mini, with one Sol attempt
only if mini exhausts its structured-output handling. Solution work uses Sol
at high effort. Transport, provider and downstream semantic failures do not
trigger model escalation. Both models debit the same ledger. Routed runs
verify a settings fingerprint when loading their model on resume.

Optional autonomous limits are `--stage-model-budget` per graph operation,
`--candidate-model-budget` for selected-candidate calls, and
`--reported-token-budget` or `--reported-cost-budget`. The last two are checked
against accumulated reported metrics before another request. In-flight
requests can cross them, and unreported usage cannot be estimated reliably.
The attempt cap remains the hard request bound. For optional cost estimates,
set `input_usd_per_million`, `output_usd_per_million` and, when needed,
`cached_input_usd_per_million` on the applicable profiles. Include actual
contract prices only. Reasoning tokens are part of billed completion tokens,
not added a second time.

Set `TASK_FACTORY_CAPTURE_MODEL_OUTPUT=1` only for private diagnostics. The
factory writes assistant content to mode-0600 files under a private run
directory. Treat these files as untrusted and potentially sensitive. Keep
them out of exports and shared logs.

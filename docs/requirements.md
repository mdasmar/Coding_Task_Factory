# Hackathon Track 1 requirements

Source: [Innodata AI Hackathon Participant Submission Process and Guidelines](Innodata%20AI%20Hackathon%20-%20Participant%20Submission%20Process%20and%20Guidelines.pdf).

## Pipeline and starting repository

- Build an automated, repeatable pipeline that reads a local clone of an approved repository and generates realistic task packages. This project selects `pallets/click`, a Python CLI toolkit. The guide lists `pip install -e .` and `pytest` as its development commands.
- Use the same real, recent, stable, unmodified base commit for every task. A release tag is preferred. The checkout must build and pass its existing tests. Record the full 40-character commit hash as `base_commit` in each `task.toml`.
- Generate five substantively different tasks involving new features or intentional changes to existing behavior. Differences must affect behavior, rules, or interactions. Bug fixes, reworded variants, and features already available upstream are out of scope.
- Use the repository's own language, dependencies, and test runner for generated tasks. The factory itself may use any language. This project uses Python 3.12 and uv, with LangGraph, Pydantic, and a configurable LLM provider planned for later phases.
- Keep model API keys in environment variables and stay within event usage limits. Standard security features are allowed. Tasks that create or exploit vulnerabilities, malicious code, and tests requiring external network access or real credentials are out of scope.

## Harbor packages and validation

Use Git for clones and patches, running Docker for isolated execution, and Harbor 0.25.x on PATH. Each task directory must contain the following.

| Path | Required content |
| --- | --- |
| `instruction.md` | Complete task requirements. This is the only file visible to the evaluated coding system. |
| `solution/` | Reference implementation as a code patch. |
| `tests/` | New feature tests, existing regression test list, and test runners. Include `fail_to_pass.json` and `pass_to_pass.json`. |
| `environment/` | Dockerfile that builds Click from the recorded base commit. |
| `task.toml` | Repository metadata, full base commit hash, and licensing. |

| Pass | Command | Expected outcome |
| --- | --- | --- |
| Baseline | `harbor run -p <task_dir> -a nop -k 1 -o <out_dir> --no-delete -y` | Base remains untouched. Feature tests fail, existing regression tests pass, and reward is 0.0. |
| Oracle | `harbor run -p <task_dir> -a oracle -k 1 -o <out_dir> --no-delete -y` | Reference patch is applied. All feature and regression tests pass, and reward is 1.0. |

Any regression failure forces a reward of 0.0. With regressions passing, reward is the fraction of feature tests that pass. A null reward indicates an environment crash.

## Submission and judging

- Submit runnable source code with complete setup and execution instructions.
- Include five inspectable sample task packages tied to their starting commit.
- Include validation evidence covering test logs, execution metrics, failure cases, and any manual fixes. Mutation testing is strongly recommended.
- Document design decisions, assumptions, reused components, model choices, variation strategy, and all tools and models used.
- Provide an end-to-end walkthrough video.

Judges assess implementation and repeatability in a standardized Docker environment, validation and test integrity, and task quality and novelty. Automated reliability takes priority over manual corrections. Teams may have one to four participants. The guide lists a live finalist presentation on December 20.

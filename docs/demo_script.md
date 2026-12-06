# Walkthrough script

Target four minutes. Record from the clean export. This walkthrough shows
the factory, recorded artifacts and the recovered wrapping task. It uses
no Azure calls and makes no claim of a fresh generation run.

| Time | Screen or command | Spoken narration |
| --- | --- | --- |
| 0:00–0:35 | Open README and the architecture diagram. | “The factory turns one fixed Click release into five different feature-development tasks. A proposed feature has to fail on the original code and pass when its solution is applied.” |
| 0:35–1:15 | Run `uv run task-factory --help`. Show the graph's discovery, Docker baseline, repair, and Harbor nodes. | “The model proposes and writes. Python checks the structured output, Git isolates the patches, and Docker runs the tests. LangGraph keeps stage results and checkpoints so compatible artifacts can be recovered.” |
| 1:15–2:00 | Run the package display commands below. | “This task exposes a long-word wrapping option. Here's the approved instruction, its feature tests, and the small generated patch. The patch preserves the existing default.” |
| 2:00–2:45 | Open the exported wrapping validation report and demonstrate the recorded outcomes. | “These are saved official Harbor runs. NOP scored zero with three expected failures. Oracle scored one, and the compatibility and original regression outcomes matched.” |
| 2:45–3:30 | Open `docs/results.md` and the mutation and repeatability summaries. | “Five independently verified packages reproduced their outcomes. Feature tests killed eight of ten valid mutants. Two long-word default-path mutants survived.” |
| 3:30–4:10 | Open the technical report's failure analysis. | “Exact-source validation rejected malformed edit anchors. We excluded a patch that shadowed an existing definition, then recovered from the approved baseline. Uninterrupted fresh generation is still unverified.” |

```sh
TASK=$(find sample_tasks -type d -name click-candidate-005 -print -quit)
sed -n '1,45p' "$TASK/instruction.md"
sed -n '1,80p' "$TASK/tests/test_feature.py"
cat "$TASK/solution/solution.patch"
find validation -type f -name 'validation_report.json' | grep 'candidate-005'
REPORT=$(find validation -type f -name 'validation_report.json' \
  | grep 'click-candidate-005-6eb9c506bb1c' | head -n 1)

if [ -n "$REPORT" ]; then
    uv run --locked python -m json.tool "$REPORT"
else
    echo "Validation report not found"
fi
```

Optional separate live segment, if time and Docker resources allow. Label
it **deterministic Harbor replay of a saved package**. First run
`uv run task-factory prepare` if the pinned checkout is absent.

```sh
uv run task-factory validate-task --task-dir "$TASK" \
  --validation-output workspace/demo-validation --validation-timeout 600 \
  --cleanup-containers
```

Close by showing the five task directories and the evidence index. Record
and review the actual video before submitting. Keep credentials off screen.

"""Provenance-checked task collection, mutation and repeatability reports."""

import json
import re
import shutil
import tempfile
import time
from pathlib import Path

from task_factory.factory_services import FactoryServices, read_json, write_json
from task_factory.factory_state import RunOptions
from task_factory.harbor_validation import inspect_package, validate_task
from task_factory.mutation import run_mutations
from task_factory.requirements_writer import load_accepted
from task_factory.solution_artifacts import load_phase5


def verified(manager, package: Path, validation: Path):
    record = read_json(package.parent / f"{package.name}.packaging.json")
    phase5, phase6 = (
        Path(record[key]) for key in ("phase5_directory", "phase6_directory")
    )
    solution = read_json(phase6 / "solution_report.json")
    discovery = Path(solution["discovery_directory"])
    service = FactoryServices(manager, package.parent, RunOptions())
    actual = service.acceptance(package, phase5, phase6, validation)
    evidence = inspect_package(package, manager)
    candidate, review = load_accepted(
        discovery, evidence.candidate_id, evidence.base_commit
    )
    return record, solution, candidate, review, actual


def overlap(left, right) -> bool:
    def terms(text):
        return set(re.findall(r"[a-z0-9]+", text.casefold()))

    a, b = terms(left.proposed_behavior), terms(right.proposed_behavior)
    if a and b and len(a & b) / len(a | b) >= 0.85:
        return True
    criteria_a = terms(" ".join(getattr(left, "acceptance_criteria", [])))
    criteria_b = terms(" ".join(getattr(right, "acceptance_criteria", [])))
    return bool(
        criteria_a
        and criteria_b
        and len(criteria_a & criteria_b) / len(criteria_a | criteria_b) >= 0.92
        and len(a & b) / max(1, len(a | b)) >= 0.6
    )


def collect(manager, run: Path, output: Path, limit: int = 5) -> dict:
    summary = read_json(run)
    qa = [
        read_json(path) | {"report": str(path)}
        for path in sorted(
            output.parent.glob("*/quality_report.json"),
            key=lambda candidate: (candidate.stat().st_mtime_ns, candidate),
        )
    ]
    output.mkdir(parents=True, exist_ok=False)
    tasks = output / "tasks"
    tasks.mkdir()
    chosen, rejected, specs, pairs = [], [], [], []
    for entry in summary["accepted"]:
        if len(chosen) == limit:
            break
        package, validation = Path(entry["package"]), Path(entry["validation"])
        try:
            record, solution, candidate, review, actual = verified(
                manager, package, validation
            )
            if any(overlap(candidate, previous) for previous in specs):
                raise ValueError("Near-identical proposed behavior")
            if any(
                item["package_checksum"] == actual["package_checksum"]
                for item in chosen
            ):
                raise ValueError("Duplicate package")
            identity = f"{package.name}-{actual['package_checksum'][:12]}"
            target = tasks / identity / package.name
            target.parent.mkdir()
            shutil.copytree(package, target)
            shutil.copyfile(
                package.parent / f"{package.name}.packaging.json",
                target.parent / f"{package.name}.packaging.json",
            )
            if inspect_package(target, manager).digest != actual["package_checksum"]:
                raise ValueError("Collected package checksum mismatch")
            for earlier, previous in zip(chosen, specs, strict=True):
                pairs.append(
                    {
                        "tasks": [earlier["task_id"], identity],
                        "behaviors": [
                            previous.proposed_behavior,
                            candidate.proposed_behavior,
                        ],
                        "domains": [previous.feature_domain, candidate.feature_domain],
                        "shared_modules": sorted(
                            set(previous.source_files) & set(candidate.source_files)
                        ),
                        "shared_api_requirements": sorted(
                            set(previous.user_facing_api_changes)
                            & set(candidate.user_facing_api_changes)
                        ),
                        "assessment": "Saved novelty review and deterministic overlap screen passed; inspect the listed behaviors for semantic equivalence.",
                    }
                )
            selected = {
                **entry,
                **actual,
                "task_id": identity,
                "collected_package": str(target.resolve()),
                "base_commit": record["base_commit"],
                "changed_files": solution["changed_files"],
                "phase5": record["phase5_directory"],
                "phase6": record["phase6_directory"],
                "discovery": solution["discovery_directory"],
                "specification": candidate.model_dump(),
                "novelty_review": review.assessment.model_dump(),
                "harbor_version": read_json(validation)["harbor_version"],
                "validation_seconds": read_json(validation)["elapsed_seconds"],
                "mutation": "pending",
                "repeatability": "pending",
            }
            for item in qa:
                if item.get("package_checksum") != actual[
                    "package_checksum"
                ] or item.get("original_validation") != str(validation.resolve()):
                    continue
                if item.get("mode") == "mutate":
                    selected["mutation"] = {
                        key: item[key] for key in ("metrics", "report", "stop_reason")
                    }
                elif item.get("mode") == "repeat-validate":
                    selected["repeatability"] = {
                        key: item[key]
                        for key in ("consistent", "report", "repeat_validation")
                    }
            chosen.append(selected)
            specs.append(candidate)
        except (ValueError, OSError, KeyError) as error:
            rejected.append({"package": str(package), "reason": str(error)})
    report = {
        "requested": limit,
        "selected": chosen,
        "complete": len(chosen) == limit,
        "rejected": rejected,
        "generation": str(run.resolve()),
        "generation_stop_reason": summary.get("stop_reason"),
        "generation_rejections": summary.get("rejected", []),
        "metrics": {
            key: summary.get(key)
            for key in (
                "elapsed_seconds",
                "model_calls",
                "token_usage",
                "retries",
                "stages",
            )
        },
    }
    write_json(output / "manifest.json", report)
    write_json(output / "diversity.json", pairs)
    (output / "summary.md").write_text(
        f"# Quality assurance\n\nSelected {len(chosen)} of {limit} tasks. "
        f"Generation stop reason: {summary.get('stop_reason')}.\n\n"
        + "\n".join(f"- {item['task_id']} — {item['title']}" for item in chosen)
        + "\n"
    )
    return report


def same_validation(old: dict, new: dict) -> bool:
    return bool(
        new.get("accepted")
        and all(
            old[agent][field] == new[agent][field]
            for agent in ("nop", "oracle")
            for field in ("reward", "counts", "outcomes")
        )
    )


def audit_task(manager, package, validation, root, mode, limit, timeout):
    record, solution, _, _, actual = verified(manager, package, validation)
    output = Path(tempfile.mkdtemp(prefix=f"{mode}-{package.name}-", dir=root))
    if mode == "mutate":
        ids = read_json(manager.report.parent / "test_ids.json")["selected"]
        inputs = load_phase5(
            Path(record["phase5_directory"]), record["base_commit"], ids
        )
        result = run_mutations(
            manager,
            inputs,
            (package / "solution/solution.patch").read_bytes(),
            set(solution["changed_files"]),
            output,
            limit,
            timeout,
        )
    else:
        new = (
            validate_task(manager, package, output, timeout=timeout, cleanup=True)
            / "validation_report.json"
        )
        fresh = read_json(new)
        if fresh.get("accepted"):
            verified(manager, package, new)
        result = {
            "consistent": same_validation(read_json(validation), fresh),
            "repeat_validation": str(new),
            "elapsed_seconds": fresh["elapsed_seconds"],
            "environment": record["environment"],
            "harbor_version": fresh.get("harbor_version"),
        }
    if inspect_package(package, manager).digest != actual["package_checksum"]:
        raise ValueError("Package changed during QA")
    result.update(
        package=str(package),
        package_checksum=actual["package_checksum"],
        original_validation=str(validation),
        mode=mode,
    )
    write_json(output / "quality_report.json", result)
    (output / "summary.md").write_text(
        f"# {mode} results\n\n"
        + (
            json.dumps(result["metrics"], indent=2)
            if mode == "mutate"
            else f"Consistent with original validation: {result['consistent']}."
        )
        + "\n"
    )
    return output


def quality_command(parser, args, manager):
    from task_factory.factory_runner import locate_run

    try:
        output = (args.qa_output or manager.workspace / "quality").resolve()
        if output.is_relative_to(manager.repo):
            raise ValueError("QA output must be outside the pinned checkout")
        if args.command == "report":
            if not args.run_id:
                raise ValueError("--run-id is required")
            run = locate_run(args.run_output or manager.workspace / "runs", args.run_id)
            target = output / f"collection-{args.run_id}"
            if target.exists():
                import uuid

                target = output / f"collection-{args.run_id}-{uuid.uuid4().hex[:10]}"
            data = collect(manager, run / "run_summary.json", target)
            print(target)
            if not data["complete"]:
                parser.exit(1, f"Selected {len(data['selected'])}/5 tasks\n")
            return
        if bool(args.task_dir) == bool(args.tasks_dir):
            raise ValueError("Select exactly one of --task-dir or --tasks-dir")
        if not 1 <= args.mutants <= 20 or not 1 <= args.qa_timeout <= 7200:
            raise ValueError("Invalid QA budget")
        if args.tasks_dir:
            entries = read_json(args.tasks_dir / "manifest.json")["selected"]
        else:
            if not args.reuse_validation:
                raise ValueError("Single-task QA requires --reuse-validation")
            entries = [
                {
                    "package": str(args.task_dir),
                    "validation": str(args.reuse_validation),
                }
            ]
        if not entries:
            raise ValueError("No validated tasks selected")
        if any(
            output.is_relative_to(Path(e[key]).resolve())
            for e in entries
            for key in ("package", "collected_package")
            if key in e
        ):
            raise ValueError("QA output must be outside task packages")
        output.mkdir(parents=True, exist_ok=True)
        failed = False
        deadline = time.monotonic() + args.qa_timeout
        for entry in entries:
            remaining = deadline - time.monotonic()
            if remaining <= 1:
                parser.exit(
                    1, "QA time budget exhausted. Completed reports were retained.\n"
                )
            package = Path(entry["package"]).resolve()
            result = audit_task(
                manager,
                package,
                Path(entry["validation"]).resolve(),
                output,
                args.command,
                args.mutants,
                remaining if args.command == "mutate" else remaining / 2,
            )
            print(result / "quality_report.json", flush=True)
            data = read_json(result / "quality_report.json")
            failed |= bool(data.get("stop_reason")) or data.get("consistent") is False
        if failed:
            parser.exit(1, "QA did not complete consistently. See report.\n")
    except (ValueError, OSError, KeyError) as error:
        parser.exit(1, f"{error}\n")

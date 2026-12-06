"""Arguments and entry points for autonomous factory runs."""

import argparse
import json
from pathlib import Path

from task_factory.factory_runner import create_run, locate_run, run_factory, run_status
from task_factory.factory_state import RunOptions
from task_factory.repository import RepositoryManager


def add_run_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--run-id")
    parser.add_argument("--run-output", type=Path)
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--analysis-file", type=Path)
    parser.add_argument("--reuse-validation", type=Path)
    parser.add_argument("--reuse-only", action="store_true")
    parser.add_argument("--pool-size", type=int)
    parser.add_argument("--legacy-probe", type=Path)
    parser.add_argument("--regenerate-tests", action="store_true", default=None)
    parser.add_argument("--candidate-budget", type=int)
    parser.add_argument("--discovery-rounds", type=int)
    parser.add_argument("--discovery-exclude", type=Path, action="append")
    parser.add_argument("--model-budget", type=int)
    parser.add_argument("--stage-model-budget", type=int)
    parser.add_argument("--candidate-model-budget", type=int)
    parser.add_argument("--reported-token-budget", type=int)
    parser.add_argument("--reported-cost-budget", type=float)
    parser.add_argument("--infrastructure-retries", type=int)
    parser.add_argument("--stage-timeout", type=float)
    parser.add_argument("--overall-timeout", type=float)
    parser.add_argument("--recursion-limit", type=int)


def factory_command(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    manager = RepositoryManager(args.root)
    root = args.run_output or manager.workspace / "runs"
    values = {
        "target": args.count,
        "pool_size": args.pool_size,
        "candidate_budget": args.candidate_budget,
        "discovery_rounds": args.discovery_rounds,
        "model_budget": args.model_budget,
        "stage_model_budget": args.stage_model_budget,
        "candidate_model_budget": args.candidate_model_budget,
        "reported_token_budget": args.reported_token_budget,
        "reported_cost_budget": args.reported_cost_budget,
        "repairs": args.max_repairs,
        "infrastructure_retries": args.infrastructure_retries,
        "stage_timeout": args.stage_timeout,
        "harbor_timeout": args.validation_timeout,
        "overall_timeout": args.overall_timeout,
        "recursion_limit": args.recursion_limit,
        "analysis": args.analysis_file,
        "discovery": args.discovery_dir,
        "discovery_exclude": tuple(str(p.resolve()) for p in args.discovery_exclude)
        if args.discovery_exclude
        else None,
        "phase5": args.phase5_dir,
        "regenerate_tests": args.regenerate_tests,
        "legacy_probe": args.legacy_probe,
        "phase6": args.phase6_dir,
        "package": args.task_dir,
        "validation": args.reuse_validation,
    }
    try:
        if args.command == "generate":
            if args.run_id is not None:
                raise ValueError("generate creates its own run ID")
            options = RunOptions(
                **{
                    key: str(value) if isinstance(value, Path) else value
                    for key, value in values.items()
                    if value is not None
                },
                reuse_only=args.reuse_only,
            )
            directory = create_run(manager, root, options, args.checkpoint)
            print(f"Run {directory.name}\n{directory}", flush=True)
            result = run_factory(directory)
        else:
            if not args.run_id:
                raise ValueError(f"{args.command} requires --run-id")
            if (
                any(value is not None for value in values.values())
                or args.checkpoint
                or args.reuse_only
            ):
                raise ValueError("Run settings are immutable after generate")
            directory = locate_run(root, args.run_id)
            if args.command == "status":
                print(json.dumps(run_status(directory), indent=2))
                return
            result = run_factory(directory, resume=True)
        print(
            f"{result['status']}: {result['accepted_count']}/{result['requested_tasks']} accepted"
        )
        print(directory / "run_summary.json")
        if result["status"] != "completed":
            from collections import Counter

            failures = Counter(row["category"] for row in result.get("rejected", []))
            if problem := result.get("failure"):
                failures[problem["category"]] += 1
            if failures:
                print(
                    "Failures: "
                    + ", ".join(f"{k}={v}" for k, v in sorted(failures.items()))
                )
            parser.exit(
                130 if result["status"] == "interrupted" else 1,
                f"{result['stop_reason']}\n",
            )
    except (ValueError, OSError, KeyError) as error:
        parser.exit(1, f"{error}\n")

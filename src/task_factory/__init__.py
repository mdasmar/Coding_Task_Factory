"""Coding Task Factory."""

import argparse
import json
import tempfile
from dataclasses import asdict
from pathlib import Path

from task_factory.analysis import RepositoryIndex
from task_factory.artifact_cleanup import archive_copy, inventory, remove_cache
from task_factory.baseline import run_baseline
from task_factory.factory_cli import add_run_arguments, factory_command
from task_factory.feature_pipeline import run_feature_review
from task_factory.harbor_package import package_task
from task_factory.harbor_validation import validate_task
from task_factory.llm import ChatModel, ModelError, ModelSettings
from task_factory.phase5 import process_candidate
from task_factory.phase6 import solve_candidate
from task_factory.quality import quality_command
from task_factory.repository import RepositoryManager


def main() -> None:
    """Run the factory's repository commands."""
    parser = argparse.ArgumentParser(prog="task-factory")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "command",
        nargs="?",
        choices=[
            "prepare",
            "baseline",
            "candidate",
            "cleanup",
            "clean",
            "analyze",
            "discover",
            "write-task",
            "solve-task",
            "package-task",
            "validate-task",
            "generate",
            "resume",
            "status",
            "mutate",
            "repeat-validate",
            "report",
        ],
    )
    parser.add_argument("name", nargs="?")
    parser.add_argument("--count", type=int)
    parser.add_argument("--discovery-dir", type=Path)
    parser.add_argument("--candidate-id")
    parser.add_argument("--phase5-dir", type=Path)
    parser.add_argument("--max-repairs", type=int, choices=range(3))
    parser.add_argument("--allow-doc", action="append", default=[])
    parser.add_argument("--phase6-dir", type=Path)
    parser.add_argument("--task-output", type=Path)
    parser.add_argument("--task-dir", type=Path)
    parser.add_argument("--validation-output", type=Path)
    parser.add_argument("--validation-timeout", type=float)
    parser.add_argument("--cleanup-containers", action="store_true")
    add_run_arguments(parser)
    parser.add_argument("--tasks-dir", type=Path)
    parser.add_argument("--qa-output", type=Path)
    parser.add_argument("--mutants", type=int, default=3)
    parser.add_argument("--qa-timeout", type=float, default=1200)
    cleanup_mode = parser.add_mutually_exclusive_group()
    cleanup_mode.add_argument("--dry-run", action="store_true")
    cleanup_mode.add_argument("--apply-cache", metavar="PATH")
    cleanup_mode.add_argument("--archive-copy", metavar="PATH")
    args = parser.parse_args()
    if args.command == "clean":
        if args.name:
            parser.error("Use --apply-cache or --archive-copy to select a path")
        try:
            if args.apply_cache:
                remove_cache(args.root, args.apply_cache)
                print(f"Removed {args.apply_cache}")
            elif args.archive_copy:
                print(archive_copy(args.root, args.archive_copy))
            else:
                print(json.dumps(inventory(args.root), indent=2))
        except (OSError, ValueError) as error:
            parser.exit(1, f"{error}\n")
        return
    if args.dry_run or args.apply_cache or args.archive_copy:
        parser.error("Cleanup options require clean")
    if args.command in {"mutate", "repeat-validate", "report"}:
        quality_command(parser, args, RepositoryManager(args.root))
        return
    if args.command in {"generate", "resume", "status"}:
        if (
            args.name
            or args.candidate_id
            or args.allow_doc
            or args.task_output
            or args.validation_output
            or args.cleanup_containers
        ):
            parser.error("Unsupported options for autonomous factory commands")
        factory_command(parser, args)
        return
    if args.count is not None and not 6 <= args.count <= 20:
        parser.error("--count must be between 6 and 20 for discovery")
    args.count = args.count if args.count is not None else 8
    if args.command == "validate-task":
        if args.task_dir is None:
            parser.error("validate-task requires --task-dir")
    elif (
        any(
            value is not None
            for value in (
                args.task_dir,
                args.validation_output,
                args.validation_timeout,
            )
        )
        or args.cleanup_containers
    ):
        parser.error("Validation options require validate-task")
    if args.command == "package-task":
        if args.phase5_dir is None or args.phase6_dir is None:
            parser.error("package-task requires --phase5-dir and --phase6-dir")
    elif args.phase6_dir is not None or args.task_output is not None:
        parser.error("--phase6-dir and --task-output require package-task")
    if args.command not in {"solve-task", "package-task"} and (
        args.phase5_dir is not None or args.max_repairs is not None or args.allow_doc
    ):
        parser.error("--phase5-dir, --max-repairs and --allow-doc require solve-task")
    if args.command == "package-task" and (
        args.max_repairs is not None or args.allow_doc
    ):
        parser.error("--max-repairs and --allow-doc require solve-task")
    if args.command == "write-task":
        if args.discovery_dir is None or args.candidate_id is None:
            parser.error("write-task requires --discovery-dir and --candidate-id")
    elif args.command == "solve-task":
        if (
            args.phase5_dir is None
            or args.discovery_dir is None
            or args.candidate_id is not None
        ):
            parser.error("solve-task requires --phase5-dir and --discovery-dir")
    elif args.discovery_dir is not None or args.candidate_id is not None:
        parser.error("--discovery-dir and --candidate-id require write-task")
    if (args.name is not None) != (args.command in {"candidate", "cleanup"}):
        parser.error("candidate and cleanup require a workspace name")
    manager = RepositoryManager(args.root)
    if args.command == "prepare":
        print(json.dumps(asdict(manager.prepare()), indent=2))
    elif args.command == "baseline":
        report = run_baseline(manager, manager.prepare())
        print(json.dumps(report, indent=2))
        if not report["passed"]:
            parser.exit(1, f"Baseline failed. See {manager.report.parent}\n")
    elif args.command == "analyze":
        pin = manager.prepare()
        summary = RepositoryIndex(manager.repo, pin.base_commit).summary
        output = manager.workspace / "repository-analysis.json"
        if manager.workspace.is_symlink():
            parser.error("The workspace directory cannot be a symlink")
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=output.parent, delete_on_close=False
        ) as stream:
            json.dump(asdict(summary), stream, indent=2)
            stream.write("\n")
            stream.flush()
            Path(stream.name).replace(output)
        print(output)
    elif args.command == "discover":
        try:
            model = ChatModel(ModelSettings.load(manager.config))
            print(run_feature_review(manager, model, args.count))
        except (ModelError, ValueError) as error:
            parser.exit(1, f"{error}\n")
    elif args.command == "write-task":
        try:
            model = ChatModel(ModelSettings.load(manager.config))
            output = process_candidate(
                manager, args.discovery_dir, args.candidate_id, model
            )
        except (ModelError, ValueError, OSError) as error:
            parser.exit(1, f"{error}\n")
        print(output)
        if not json.loads((output / "baseline_report.json").read_text())["passed"]:
            parser.exit(1, "Phase 5 validation failed. See baseline_report.json.\n")
    elif args.command == "solve-task":
        try:
            model = ChatModel(ModelSettings.load(manager.config))
            options = (
                {} if args.max_repairs is None else {"max_repairs": args.max_repairs}
            )
            output = solve_candidate(
                manager,
                args.phase5_dir,
                args.discovery_dir,
                model,
                approved_docs=set(args.allow_doc),
                **options,
            )
        except (ModelError, ValueError, KeyError, OSError) as error:
            parser.exit(1, f"{error}\n")
        print(output)
        if not json.loads((output / "solution_report.json").read_text())["passed"]:
            parser.exit(1, "Phase 6 verification failed. See solution_report.json.\n")
    elif args.command == "package-task":
        try:
            print(
                package_task(
                    manager,
                    args.phase5_dir,
                    args.phase6_dir,
                    args.task_output or manager.root / "outputs" / "tasks",
                )
            )
        except (ValueError, KeyError, OSError) as error:
            parser.exit(1, f"{error}\n")
    elif args.command == "validate-task":
        try:
            options = (
                {}
                if args.validation_timeout is None
                else {"timeout": args.validation_timeout}
            )
            output = validate_task(
                manager,
                args.task_dir,
                args.validation_output or manager.workspace / "validations",
                cleanup=args.cleanup_containers,
                **options,
            )
        except (ValueError, OSError) as error:
            parser.exit(1, f"{error}\n")
        print(output)
        if not json.loads((output / "validation_report.json").read_text())["accepted"]:
            parser.exit(
                1, "Harbor validation rejected the task. See validation_report.json.\n"
            )
    elif args.command == "candidate":
        print(manager.create_candidate(args.name))
    elif args.command == "cleanup":
        manager.remove_candidate(args.name)
    else:
        print("Task Factory initialized.")

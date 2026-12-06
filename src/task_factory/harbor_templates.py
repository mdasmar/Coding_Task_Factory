"""Deterministic templates for a Harbor 0.25 task."""

import json
import shlex

from task_factory.repository import RepositoryPin

PYTHON_IMAGE = "python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
BUILD_DEPENDENCY = "flit_core==3.12.0"

TEST_SH = """#!/bin/sh
set -eu
mkdir -p /logs/verifier
rm -f /logs/verifier/reward.txt /logs/verifier/rewards.json
exec /opt/click-env/bin/python /tests/verify.py
"""


def solve_script(commit: str) -> str:
    return f"""#!/bin/sh
set -eu
cd /app
test "$(git rev-parse HEAD)" = {commit}
test -z "$(git status --porcelain --untracked-files=all)"
git apply --check --index /solution/solution.patch
git apply --index /solution/solution.patch
"""


def dockerfile(pin: RepositoryPin, dependencies: list[str]) -> str:
    requirements = shlex.join([BUILD_DEPENDENCY, *dependencies])
    return f"""FROM {PYTHON_IMAGE}
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates less \\
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN git init -q && git remote add origin {shlex.quote(pin.url)} \\
    && git fetch --depth=1 origin {pin.base_commit} \\
    && git switch --detach FETCH_HEAD \\
    && test "$(git rev-parse HEAD)" = {pin.base_commit}
ENV PATH="/opt/click-env/bin:${{PATH}}" PYTHONDONTWRITEBYTECODE=1
RUN python -m venv /opt/click-env \\
    && python -m pip install --no-cache-dir {requirements} \\
    && python -m pip install --no-cache-dir --no-build-isolation --no-deps -e . \\
    && test -z "$(git status --porcelain --untracked-files=all)"
"""


def task_toml(pin: RepositoryPin, identifier: str, title: str) -> str:
    def quote(value: str) -> str:
        return json.dumps(value, ensure_ascii=False)

    return f"""schema_version = "1.4"

[task]
name = {quote("task-factory/" + identifier)}
description = {quote(title)}

[metadata]
task_id = {quote(identifier)}
repository_url = {quote(pin.url)}
base_commit = {quote(pin.base_commit)}
license = {quote(pin.license)}
license_file = {quote(pin.license_file)}
language = "Python"
category = "feature-development"

[agent]
timeout_sec = 900.0

[verifier]
timeout_sec = 420.0
network_mode = "no-network"

[environment]
build_timeout_sec = 600.0
workdir = "/app"
cpus = 2
memory_mb = 1024
storage_mb = 4096
"""

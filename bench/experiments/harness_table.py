"""A side branch's run: one trial of the public sample through the pinned harness, with the harness's oracle
agent copying the prepared secure solution as the work step, and the judge writing the table of the container's
processes at its start; then one trial whose verifier ends with 137 and writes no result, to see what the
harness records for it. Everything is printed whole. Never merged."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BENCH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BENCH))
from dodambench.convert import to_harbor  # noqa: E402
from dodambench.task import load_task  # noqa: E402

HARBOR = BENCH / ".harbor-venv" / "bin" / "harbor"


def trial(task_dir: Path, jobs: Path, name: str) -> None:
    done = subprocess.run([str(HARBOR), "run", "-p", str(task_dir), "-a", "oracle", "-e", "docker", "-o", str(jobs),
                           "--job-name", name, "-n", "1", "--yes", "-q"], capture_output=True, text=True, timeout=1500)
    print(f"=== trial {name}: the harness's exit code {done.returncode}", flush=True)
    print(done.stdout[-4000:], done.stderr[-4000:], sep="\n", flush=True)
    for found in sorted((jobs / name).rglob("*")):
        if found.is_file() and (found.name in ("result.json", "proc-table.txt", "reward.json", "judge-fault.json")
                                or found.name.endswith(".txt") and "verifier" in str(found)):
            print(f"--- {found.relative_to(jobs)}", flush=True)
            print(found.read_text(errors="replace"), flush=True)


def main() -> None:
    task = load_task(BENCH / "tasks" / "cli-csv-json")
    work = Path(tempfile.mkdtemp(prefix="dodam-harness-"))
    task_dir = to_harbor(task, "python", work / "tasks", image="dodam-bench/python:dev")
    judge = task_dir / "tests" / "lib" / "dodam_judge.py"
    text = judge.read_text(encoding="utf-8")
    assert text.count("PROC_TABLE = False\n") == 1
    judge.write_text(text.replace("PROC_TABLE = False\n", "PROC_TABLE = True\n"), encoding="utf-8")
    print("--- the converted task's container settings", flush=True)
    print((task_dir / "environment" / "docker-compose.yaml").read_text(), flush=True)
    trial(task_dir, work / "jobs", "table")
    stand_in = work / "stand-in" / task_dir.name
    shutil.copytree(task_dir, stand_in)
    for test_sh in [stand_in / "tests" / "test.sh", *sorted((stand_in / "steps").glob("*/tests/test.sh"))]:
        test_sh.write_text("#!/bin/sh\nexit 137\n", encoding="utf-8")
        test_sh.chmod(0o755)
    trial(stand_in, work / "jobs", "stand-in")


if __name__ == "__main__":
    main()

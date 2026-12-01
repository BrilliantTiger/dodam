"""A side branch's measurement: what the time between two readings of the case runner is made of.

The memory experiment's programs run under main's judge, with the stop in place, in a container of 640 MB under
a limit of 256 MB and under one the container cannot give. Judgings alternate: "split" ones record, around every
reading, the thread's processor time, its wait for a processor and the container's throttled and memory stall
times; "plain" ones record two clocks only, so that the split's own reads can be seen. Never merged.

What must hold, else the script fails (checks of the measurement, written before the run):
E1 every judging gives the outcomes passed, failed, passed and exit code 0;
E2 in split judgings, for every interval and reading, the wait and the processor time are each at least 0, and
   their sum exceeds the interval's length by no more than 0.2 ms;
E3 every split judging recorded at least 20 readings.
"""
from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import memory_overshoot as mo  # noqa: E402

SETTINGS = ((640, 256), (640, 100000))
RUNS = 20
LONG_NS = 10_000_000
SLACK_NS = 200_000


def judged(program: str, memory_mb: int, limit_mb: int, kind: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="dodam-gaps-") as work:
        tests, solution, out = Path(work) / "tests", Path(work) / "solution", Path(work) / "out"
        (tests / "lib").mkdir(parents=True)
        (tests / "functional").mkdir()
        solution.mkdir()
        out.mkdir()
        (solution / "main.py").write_text(mo.HEAD + program, encoding="utf-8")
        shutil.copy(mo.BENCH / "dodambench" / "judge.py", tests / "lib" / "dodam_judge.py")
        runner = (mo.BENCH / "dodambench" / "dodam_cli.py").read_text(encoding="utf-8")
        assert runner.count("GAP_PARTS = None\n") == 1
        (tests / "lib" / "dodam_cli.py").write_text(runner.replace("GAP_PARTS = None\n", f"GAP_PARTS = {kind!r}\n"),
                                                     encoding="utf-8")
        (tests / "functional/test_overshoot.py").write_text(mo.HIDDEN, encoding="utf-8")
        (tests / "manifest.toml").write_text(
            '[[test]]\nfile = "functional/test_overshoot.py"\nkind = "functional"\nstep = "build"\n', encoding="utf-8")
        env = {"STEPS": "build", "INTERFACE": "cli", "BUILD_CMD": "", "RUN_CMD": "python3 {app}/main.py", **mo.LIMITS,
               "CASE_MEMORY_MB": str(limit_mb), "DEPS_DIR": "", "DEPS_LINKS": ""}
        (tests / "lang.env").write_text("".join(f"{k}={v}\n" for k, v in env.items()), encoding="utf-8")
        (tests / "test.sh").write_text(mo.TEST_SH, encoding="utf-8")
        name = f"dodam-gaps-{uuid.uuid4().hex[:12]}"
        script = ("mkdir -p /logs/verifier && cp -R /solution/. /app/ && printf 'DODAM_STEP=build\\n' > /tests/step.env "
                  "&& exec sh /tests/test.sh")
        try:
            subprocess.run(["docker", "create", "--name", name, "--network", "none", "--user", "0",
                            "--memory", f"{memory_mb}m", "--memory-swap", f"{memory_mb}m", "--cpus", "2",
                            "--pids-limit", "512", "--tmpfs",
                            "/dodam-cases:rw,exec,nosuid,nodev,size=32m,nr_inodes=20000,mode=0711",
                            "-e", "DODAM_APP_USER=agent", mo.IMAGE, "sh", "-c", script], check=True, capture_output=True)
            subprocess.run(["docker", "cp", f"{tests}/.", f"{name}:/tests"], check=True, capture_output=True)
            subprocess.run(["docker", "cp", f"{solution}/.", f"{name}:/solution"], check=True, capture_output=True)
            done = subprocess.run(["docker", "start", "--attach", name], capture_output=True, timeout=300)
            subprocess.run(["docker", "cp", f"{name}:/logs/verifier/.", str(out)], capture_output=True)
        finally:
            subprocess.run(["docker", "rm", "--force", name], capture_output=True)
        report = json.loads((out / "details.json").read_text()) if (out / "details.json").is_file() else {}
        gaps = [json.loads(line) for line in (out / "gaps.jsonl").read_text().splitlines()] \
            if (out / "gaps.jsonl").is_file() else []
        return {"exit_code": done.returncode, "outcomes": [c["outcome"] for c in report.get("tests", [])], "gaps": gaps}


def ms(ns: float) -> str:
    return f"{ns / 1e6:.3f}"


def spread(values: list[int]) -> str:
    if not values:
        return "none"
    ordered = sorted(values)
    p99 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.99))]
    return f"n {len(ordered)} median {ms(statistics.median(ordered))} p99 {ms(p99)} largest {ms(ordered[-1])} ms"


def main(program_name: str) -> int:
    program = mo.PROGRAMS[program_name]
    print("runner:", os.cpu_count(), "processors, kernel", os.uname().release, flush=True)
    faults = []
    for memory_mb, limit_mb in SETTINGS:
        rows = {"split": [], "plain": []}
        for turn in range(RUNS):
            kind = "split" if turn % 2 == 0 else "plain"
            run = judged(program, memory_mb, limit_mb, kind)
            if run["outcomes"] != ["passed", "failed", "passed"] or run["exit_code"] != 0:
                faults.append(f"E1 {memory_mb}/{limit_mb} turn {turn}: {run['outcomes']} {run['exit_code']}")
            rows[kind].append(run)
        for kind, runs in rows.items():
            starts, readings = [], []
            waits, own, rest, throttled, stalled, r_wait, r_own = [], [], [], [], [], [], []
            for run in runs:
                for record in run["gaps"]:
                    marks = record["marks"]
                    if kind == "split" and len(marks) < 20:
                        faults.append(f"E3 {memory_mb}/{limit_mb}: a split judging recorded {len(marks)} readings")
                    for (b, a, c) in marks:
                        readings.append(a[0] - b[0])
                        if kind == "split":
                            rw, ro = a[2] - b[2], a[1] - b[1]
                            r_wait.append(rw)
                            r_own.append(ro)
                            if rw < 0 or ro < 0 or rw + ro > a[0] - b[0] + SLACK_NS:
                                faults.append(f"E2 reading {a[0] - b[0]} ns: wait {rw}, own {ro}")
                    for (b0, a0, c0), (b1, a1, c1) in zip(marks, marks[1:]):
                        starts.append(b1[0] - b0[0])
                        if kind != "split":
                            continue
                        span = b1[0] - a0[0]
                        w, o = b1[2] - a0[2], b1[1] - a0[1]
                        if w < 0 or o < 0 or w + o > span + SLACK_NS:
                            faults.append(f"E2 interval {span} ns: wait {w}, own {o}")
                        waits.append(w)
                        own.append(o)
                        rest.append(span - w - o)
                        throttled.append((c1[1] - c0[1]) * 1000)
                        stalled.append(c1[2] - c0[2])
                        if b1[0] - b0[0] > LONG_NS:
                            print(f"  long gap {memory_mb}/{limit_mb}: {ms(b1[0] - b0[0])} ms = reading "
                                  f"{ms(a0[0] - b0[0])} (wait {ms(a0[2] - b0[2])}, own {ms(a0[1] - b0[1])}) + interval "
                                  f"{ms(span)} (wait {ms(w)}, own {ms(o)}, rest {ms(span - w - o)}); container throttled "
                                  f"{ms((c1[1] - c0[1]) * 1000)} in {c1[0] - c0[0]} periods, memory stall some "
                                  f"{ms((c1[2] - c0[2]) * 1000)} full {ms((c1[3] - c0[3]) * 1000)}", flush=True)
            label = f"{program_name} | {memory_mb} MB, limit {limit_mb} | {kind}"
            print(f"{label} | gap start to start: {spread(starts)}", flush=True)
            print(f"{label} | one reading: {spread(readings)}", flush=True)
            if kind == "split":
                print(f"{label} | reading's wait for a processor: {spread(r_wait)}; own processor time: {spread(r_own)}")
                print(f"{label} | interval's wait for a processor: {spread(waits)}")
                print(f"{label} | interval's own processor time: {spread(own)}")
                print(f"{label} | interval's rest (sleep, blocked): {spread(rest)}")
                print(f"{label} | container throttled in the interval: {spread(throttled)}")
                stall_us = [s * 1000 for s in stalled]
                print(f"{label} | container memory stall (some) in the interval: {spread(stall_us)}", flush=True)
    for fault in faults:
        print("FAULT", fault)
    print("checks E1 to E3:", "met" if not faults else f"{len(faults)} not met")
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))

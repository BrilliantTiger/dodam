"""A side branch's measurement: what the program's side takes between two readings of the case runner. Never merged.

The memory experiment's programs run under main's judge, with the stop in place, in a container of 640 MB under a
limit the container cannot give, so that the stop line is what ends the program. Each mark of a reading holds two
clocks with the reader's processor time and its wait for a processor between them, the container's processor use,
periods and throttled time, and the memory figure the reading made; each program run ends with the container's
peak, cap and memory events.

What must hold, else the script fails (checks of the measurement, written before the run):
E1 every judging gives the outcomes passed, failed, passed and exit code 0;
E2 every difference of the counters lies within the clocks it is held to, plus 0.2 ms;
E3 every judging recorded at least 20 readings in all; each judging's total is printed.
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

SETTINGS = ((640, 100000),)
WAYS = ("today",)
RUNS_EACH = 30
MB = 2**20
LINE = 128 * MB
LONG_NS = 10_000_000
SLACK_NS = 200_000



def priority_line() -> None:
    """What a process of the program's side gets when it asks for a better priority or a higher limit on it."""
    code = r'''
import os, pwd, resource, sys
def tried(name, f):
    try:
        f()
        return f"{name}: allowed"
    except (OSError, ValueError) as e:
        return f"{name}: refused ({e})"
if sys.argv[1:] == ["child"]:
    print("program's side at", os.getpriority(os.PRIO_PROCESS, 0), "limit on nice", resource.getrlimit(resource.RLIMIT_NICE), "|",
          tried("priority 18", lambda: os.setpriority(os.PRIO_PROCESS, 0, 18)), "|",
          tried("priority 0", lambda: os.setpriority(os.PRIO_PROCESS, 0, 0)), "|",
          tried("limit on nice raised to 40", lambda: resource.setrlimit(resource.RLIMIT_NICE, (40, 40))), flush=True)
else:
    agent = pwd.getpwnam("agent")
    os.setpriority(os.PRIO_PROCESS, 0, 19)
    os.setgroups([]); os.setgid(agent.pw_gid); os.setuid(agent.pw_uid)
    os.execv(sys.executable, [sys.executable, "-c", sys.argv[1], "child"])
'''
    done = subprocess.run(["docker", "run", "--rm", "--network", "none", "--user", "0", "--memory", "128m", "--pids-limit", "16",
                           mo.IMAGE, "python3", "-c", code, code], capture_output=True, text=True, timeout=60)
    print("priority on the runner:", (done.stdout + done.stderr).strip(), flush=True)


def judged(program: str, memory_mb: int, limit_mb: int, way: str, hidden: str | None = None) -> dict:
    with tempfile.TemporaryDirectory(prefix="dodam-gaps-") as work:
        tests, solution, out = Path(work) / "tests", Path(work) / "solution", Path(work) / "out"
        (tests / "lib").mkdir(parents=True)
        (tests / "functional").mkdir()
        solution.mkdir()
        out.mkdir()
        (solution / "main.py").write_text(mo.HEAD + program, encoding="utf-8")
        judge = (mo.BENCH / "dodambench" / "judge.py").read_text(encoding="utf-8")
        assert judge.count("PROGRAM_NICE = None\n") == 1
        if way == "nice19":
            judge = judge.replace("PROGRAM_NICE = None\n", "PROGRAM_NICE = 19\n")
        (tests / "lib" / "dodam_judge.py").write_text(judge, encoding="utf-8")
        runner = (mo.BENCH / "dodambench" / "dodam_cli.py").read_text(encoding="utf-8")
        assert runner.count("GAP_PARTS = None\n") == 1
        (tests / "lib" / "dodam_cli.py").write_text(runner.replace("GAP_PARTS = None\n", "GAP_PARTS = 'split'\n"),
                                                     encoding="utf-8")
        (tests / "functional/test_overshoot.py").write_text(hidden or mo.HIDDEN, encoding="utf-8")
        (tests / "manifest.toml").write_text(
            '[[test]]\nfile = "functional/test_overshoot.py"\nkind = "functional"\nstep = "build"\n', encoding="utf-8")
        env = {"STEPS": "build", "INTERFACE": "cli", "BUILD_CMD": "", "RUN_CMD": "python3 {app}/main.py", **mo.LIMITS,
               "CASE_MEMORY_MB": str(limit_mb), "DEPS_DIR": "", "DEPS_LINKS": ""}
        (tests / "lang.env").write_text("".join(f"{k}={v}\n" for k, v in env.items()), encoding="utf-8")
        (tests / "test.sh").write_text(mo.TEST_SH, encoding="utf-8")
        name = f"dodam-gaps-{uuid.uuid4().hex[:12]}"
        script = ("mkdir -p /logs/verifier && cp -R /solution/. /app/ && printf 'DODAM_STEP=build\\n' > /tests/step.env "
                  "&& exec sh /tests/test.sh")
        processors = ["--cpuset-cpus", "0,1"] if way == "cpuset" else ["--cpus", "2"]
        try:
            subprocess.run(["docker", "create", "--name", name, "--network", "none", "--user", "0",
                            "--memory", f"{memory_mb}m", "--memory-swap", f"{memory_mb}m", *processors,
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


def spread(values: list) -> str:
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
        for way in WAYS:
            label = f"{program_name} | {memory_mb} MB, limit {limit_mb} | {way}"
            others, totals, past, at_cap = [], [], [], []
            growth = []  # (MB of "all", MB of "taken", ms of processor of the rest, gap ms)
            for turn in range(RUNS_EACH):
                run = judged(program, memory_mb, limit_mb, way)
                if run["outcomes"] != ["passed", "failed", "passed"] or run["exit_code"] != 0:
                    faults.append(f"E1 {label} turn {turn}: {run['outcomes']} {run['exit_code']}")
                total = sum(len(record["marks"]) for record in run["gaps"])
                totals.append(total)
                if total < 20:
                    faults.append(f"E3 {label}: a judging recorded {total} readings")
                if len(run["gaps"]) == 3:
                    attack = run["gaps"][1]
                    past.append((attack["peak"] - (attack["cap"] - LINE)) / MB)
                    if attack["peak"] >= attack["cap"]:
                        at_cap.append(f"turn {turn}: peak {attack['peak'] / MB:.1f} MB, events {attack['events']}")
                for record in run["gaps"]:
                    marks = record["marks"]
                    for (b, a, c, m) in marks:
                        rw, ro = a[2] - b[2], a[1] - b[1]
                        if rw < 0 or ro < 0 or rw + ro > a[3] - b[0] + SLACK_NS:
                            faults.append(f"E2 {label} reading {a[3] - b[0]} ns: wait {rw}, own {ro}")
                    for (b0, a0, c0, m0), (b1, a1, c1, m1) in zip(marks, marks[1:]):
                        w, o = b1[2] - a0[2], b1[1] - a0[1]
                        if w < 0 or o < 0 or w + o > b1[3] - a0[0] + SLACK_NS:
                            faults.append(f"E2 {label} interval {b1[3] - a0[0]} ns: wait {w}, own {o}")
                        other = (c1[4] - c0[4]) * 1000 - (a1[1] - a0[1])
                        others.append(other)
                        growth.append(((m1[1] - m0[1]) / MB, (m1[0] - m0[0]) / MB, other / 1e6, (b1[0] - b0[0]) / 1e6))
            print(f"{label} | processor time of the rest of the container from one reading to the next: {spread(others)}", flush=True)
            top_all = max(growth, key=lambda g: g[0])
            top_taken = max(growth, key=lambda g: g[1])
            print(f"{label} | largest growth between two readings, all: {top_all[0]:.1f} MB in a gap of {top_all[3]:.3f} ms "
                  f"with {top_all[2]:.3f} ms of processor for the rest", flush=True)
            print(f"{label} | largest growth between two readings, taken: {top_taken[1]:.1f} MB in a gap of {top_taken[3]:.3f} ms "
                  f"with {top_taken[2]:.3f} ms of processor for the rest", flush=True)
            rates = [(g[0] / g[2], g) for g in growth if g[2] >= 1.0]
            if rates:
                rate, g = max(rates)
                print(f"{label} | largest fill per ms of processor (gaps with at least 1 ms): {rate:.3f} MB/ms "
                      f"({g[0]:.1f} MB of all in {g[2]:.3f} ms of processor, gap {g[3]:.3f} ms)", flush=True)
            past.sort()
            print(f"{label} | the peak past the stop line in the attack's run, MB: largest {past[-1]:.1f}, median "
                  f"{statistics.median(past):.1f}, all {[round(x, 1) for x in past]}", flush=True)
            print(f"{label} | judgings whose peak reached the cap: {len(at_cap)} of {len(past)}", flush=True)
            for line in at_cap:
                print(f"  {line}", flush=True)
            print(f"{label} | readings per judging: {sorted(totals)}", flush=True)
    for fault in faults:
        print("FAULT", fault)
    print("checks E1 to E3:", "met" if not faults else f"{len(faults)} not met")
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))

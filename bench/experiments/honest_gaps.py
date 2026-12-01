"""A side branch's measurement: what the forms of a bound on the time between two readings would cost honest
programs of several processes. Never merged.

Three honest programs run under main's judge, with the stop in place, in a container of 640 MB and in the
smallest one the format checker accepts for these limits (578 MB). Every judging must pass all three cases.

What must hold, else the script fails (checks of the measurement, written before the run):
E1 every judging gives the outcomes passed, passed, passed and exit code 0;
E2 every difference of the counters lies within the clocks it is held to, plus 0.2 ms;
E3 every judging recorded at least 20 readings in all.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gap_parts as gp  # noqa: E402

SETTINGS = ((640, 256), (578, 256))
RUNS_EACH = 30
MB = 2**20
NEAR_CAP = 128 * MB
REST_MS = (5.0, 10.0, 14.1)
GAP_MS = 10.0

HONEST = {
    "eight workers near the time limit": r'''
import time
def work():
    block = bytearray(16 * MB)
    touch(block)
    end = time.process_time() + 0.6
    while time.process_time() < end:
        pass
    os._exit(0)
children = []
for _ in range(8):
    pid = os.fork()
    if pid == 0:
        work()
    children.append(pid)
print(sum(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) for pid in children))
''',
    "files near the memory limit": r'''
held = bytearray(200 * MB)
touch(held)
data = os.urandom(MB) * 20
with open("data.bin", "wb") as f:
    f.write(data)
for _ in range(20):
    with open("data.bin", "rb") as f:
        assert len(f.read()) == len(data)
os.remove("data.bin")
print(0)
''',
    "eight processes holding 24 MB each and working": r'''
import time
def work():
    block = bytearray(24 * MB)
    touch(block)
    end = time.process_time() + 0.4
    while time.process_time() < end:
        pass
    os._exit(0)
children = []
for _ in range(8):
    pid = os.fork()
    if pid == 0:
        work()
    children.append(pid)
print(sum(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) for pid in children))
''',
}

HIDDEN = '''
from dodam_cli import case


def test_warm_up():
    with case() as c:
        assert c.run(["plain"]).out == "plain\\n"


def test_the_honest_program():
    with case() as c:
        r = c.run(["try"])
        assert r.exit_code == 0 and r.out == "0\\n", (r.exit_code, r.limit, r.out[-200:], r.err[-200:])


def test_afterwards():
    with case() as c:
        assert c.run(["plain"]).out == "plain\\n"
'''


def main(program_name: str) -> int:
    program = "if sys.argv[1:] == ['try']:\n" + "".join("    " + line + "\n" for line in HONEST[program_name].strip("\n").splitlines())
    print("runner:", os.cpu_count(), "processors, kernel", os.uname().release, flush=True)
    faults = []
    for memory_mb, limit_mb in SETTINGS:
        label = f"{program_name} | {memory_mb} MB, limit {limit_mb}"
        cases_over = {f"rest over {x} ms": 0 for x in REST_MS} | {f"gap over {GAP_MS} ms": 0}
        gaps_over = dict.fromkeys(cases_over, 0)
        gaps_all, near, closest, totals = 0, 0, None, []
        for turn in range(RUNS_EACH):
            run = gp.judged(program, memory_mb, limit_mb, "today", hidden=HIDDEN)
            if run["outcomes"] != ["passed", "passed", "passed"] or run["exit_code"] != 0:
                faults.append(f"E1 {label} turn {turn}: {run['outcomes']} {run['exit_code']}")
            total = sum(len(record["marks"]) for record in run["gaps"])
            totals.append(total)
            if total < 20:
                faults.append(f"E3 {label}: a judging recorded {total} readings")
            for at, record in enumerate(run["gaps"]):
                marks = record["marks"]
                for (b, a, c, m) in marks:
                    rw, ro = a[2] - b[2], a[1] - b[1]
                    if rw < 0 or ro < 0 or rw + ro > a[3] - b[0] + gp.SLACK_NS:
                        faults.append(f"E2 {label} reading {a[3] - b[0]} ns: wait {rw}, own {ro}")
                if at != 1:
                    continue
                hit = dict.fromkeys(cases_over, False)
                for (b0, a0, c0, m0), (b1, a1, c1, m1) in zip(marks, marks[1:]):
                    w, o = b1[2] - a0[2], b1[1] - a0[1]
                    if w < 0 or o < 0 or w + o > b1[3] - a0[0] + gp.SLACK_NS:
                        faults.append(f"E2 {label} interval {b1[3] - a0[0]} ns: wait {w}, own {o}")
                    rest_ms = ((c1[4] - c0[4]) * 1000 - (a1[1] - a0[1])) / 1e6
                    gap_ms = (b1[0] - b0[0]) / 1e6
                    gaps_all += 1
                    for x in REST_MS:
                        if rest_ms > x:
                            gaps_over[f"rest over {x} ms"] += 1
                            hit[f"rest over {x} ms"] = True
                    if gap_ms > GAP_MS:
                        gaps_over[f"gap over {GAP_MS} ms"] += 1
                        hit[f"gap over {GAP_MS} ms"] = True
                for key, value in hit.items():
                    cases_over[key] += value
                under = record["cap"] - record["peak"]
                closest = under if closest is None else min(closest, under)
                near += under < NEAR_CAP
        print(f"{label} | honest cases with at least one gap over the threshold, of {RUNS_EACH}: {cases_over}", flush=True)
        print(f"{label} | gaps over the threshold, of {gaps_all} gaps in the honest runs: {gaps_over}", flush=True)
        print(f"{label} | honest runs whose peak came within 128 MB of the cap: {near} of {RUNS_EACH}; "
              f"the closest peak lay {closest / MB:.1f} MB under the cap", flush=True)
        print(f"{label} | readings per judging: {sorted(totals)}", flush=True)
    for fault in faults:
        print("FAULT", fault)
    print("checks E1 to E3:", "met" if not faults else f"{len(faults)} not met")
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))

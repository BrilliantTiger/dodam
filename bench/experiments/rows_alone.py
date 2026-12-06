"""On the side branch only, never merged: the breaking rule's own functions, run alone on every row of the functions
the last commit touched: in the frame, the reading of a group's members, the one sending function, the leader's
absence, the wait for a group, end_group, the end of the held group, clean_earlier, the record's group, the batch's
close, the module's close and the command whole (with its inner functions); in the job, the two statements that ask
the job's program to end through the record."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frame_breaks as fb  # noqa: E402

FRAME, JOB = fb.FRAME, fb.JOB
FUNCTIONS = {"group_members", "send_confirmed", "_group_exists", "_leader_gone", "_group_ended", "end_group",
             "_end_held_group", "clean_earlier", "record_group", "forget_group", "signal_recorded", "close",
             "run_command", "signal_group", "end_child", "end_what_is_left"}
JOB_FIND = "held.signal_recorded(signal.SIGTERM)"
EXPECTED = 124


def main(argv):
    index, parts = (int(n) for n in argv[1].split("/"))
    found = fb.breaks()
    chosen = [b for b in found if (b["file"] == FRAME and b["function"] in FUNCTIONS) or (
        b["file"] == JOB and b["find"].strip() == JOB_FIND)]
    print(json.dumps({"chosen": len(chosen), "of": len(found),
                      "functions": sorted({f"{b['file']}:{b['function']}" for b in chosen})}), flush=True)
    if len(chosen) != EXPECTED:
        return 2
    mine = chosen[index - 1::parts]
    for file in sorted({b["file"] for b in mine}):
        base = fb.run_one(None, file)
        print(f"nothing taken out        {base['seconds']:6.1f}s  {file}: {base['verdict']}", flush=True)
        if base["verdict"] != "SURVIVES":
            print(base["output"], flush=True)
            return 2
    left = 0
    for brk in mine:
        result = fb.run_one(brk, brk["file"])
        left += not result["verdict"].startswith("caught")
        print(f"{result['verdict']:24} {result['seconds']:6.1f}s  {result['file']}:{result['line']} {result['kind']} "
              f"in {result['function']}: {result['find'].strip()[:120]}", flush=True)
        print("\n".join("    | " + line for line in result["output"].splitlines()), flush=True)
    print(json.dumps({"part": argv[1], "breaks": len(mine), "not_caught": left}), flush=True)
    return 1 if left else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

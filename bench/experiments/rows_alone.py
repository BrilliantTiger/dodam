"""On the side branch only, never merged: the breaking rule's own functions, run on the rows of the functions that the
last two commits of the pull request changed (close, stop, _measure and _run of the frame) alone."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frame_breaks as fb  # noqa: E402

FILE = "bench/dodambench/frame.py"
FUNCTIONS = {"close", "stop", "_measure", "_run"}


def main(argv):
    index, parts = (int(n) for n in argv[1].split("/"))
    found = fb.breaks()
    chosen = [b for b in found if b["file"] == FILE and b["function"] in FUNCTIONS]
    print(json.dumps({"chosen": len(chosen), "of": len(found),
                      "functions": sorted({b["function"] for b in chosen})}), flush=True)
    if {b["function"] for b in chosen} != FUNCTIONS:
        return 2
    mine = chosen[index - 1::parts]
    base = fb.run_one(None, FILE)
    print(f"nothing taken out        {base['seconds']:6.1f}s  {FILE}: {base['verdict']}", flush=True)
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

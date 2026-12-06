"""On the side branch only, never merged: the breaking rule's own functions, run alone on every row of the lines the
pull request's last code commit changed in the frame and in the job, and of the three lines the coordinator named."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frame_breaks as fb  # noqa: E402

LINES = {fb.FRAME: {105, 871, 872, 876, 1075, 1083, 1084, 1088, 1122, 1261, 1262, 1295, 1326, 1351, 1355, 1360, 1361, 1367, 1746, 1751},
         fb.JOB: {979, 983}}
EXPECTED = 49


def main(argv):
    index, parts = (int(n) for n in argv[1].split("/"))
    found = fb.breaks()
    chosen = [b for b in found if b["line"] in LINES.get(b["file"], set())]
    print(json.dumps({"chosen": len(chosen), "of": len(found),
                      "lines": sorted({f"{b['file']}:{b['line']}" for b in chosen})}), flush=True)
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

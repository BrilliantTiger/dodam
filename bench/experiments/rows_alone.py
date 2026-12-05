"""On the side branch only (line 180 and 182 again, the test of the settings folder mended), never merged: the breaking rule's own functions, run on the rows named here alone."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frame_breaks as fb  # noqa: E402

WANT = [["bench/dodambench/frame.py",180,"condition made false"],["bench/dodambench/frame.py",180,"operand taken out"],["bench/dodambench/frame.py",182,"refusal taken out"]]


def main(argv):
    index, parts = (int(n) for n in argv[1].split("/"))
    found = fb.breaks()
    keys = {tuple(w) for w in WANT}
    chosen = [b for b in found if (b["file"], b["line"], b["kind"]) in keys]
    missing = sorted(keys - {(b["file"], b["line"], b["kind"]) for b in chosen})
    print(json.dumps({"chosen": len(chosen), "of": len(found), "missing": missing}), flush=True)
    if missing:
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

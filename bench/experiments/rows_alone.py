"""On the side branch only, never merged: the breaking rule's own functions, run on the rows named here alone."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frame_breaks as fb  # noqa: E402

WANT = [["bench/dodambench/frame.py",182,"refusal taken out"],["bench/dodambench/frame.py",520,"element taken out"],["bench/dodambench/frame.py",524,"element taken out"],["bench/dodambench/frame.py",1091,"operand taken out"],["bench/dodambench/frame.py",162,"condition made false"],["bench/dodambench/frame.py",186,"condition made false"],["bench/dodambench/frame.py",468,"condition made false"],["bench/dodambench/frame.py",471,"refusal taken out"],["bench/dodambench/frame.py",625,"condition made true"],["bench/dodambench/frame.py",768,"condition made false"],["bench/dodambench/frame.py",153,"element taken out"],["bench/dodambench/frame.py",180,"operand taken out"],["bench/dodambench/frame.py",770,"operand taken out"],["bench/dodambench/frame.py",469,"refusal taken out"],["bench/dodambench/frame.py",769,"refusal taken out"],["bench/dodambench/frame.py",189,"condition made true"],["bench/dodambench/frame.py",625,"shape made a wildcard"],["bench/dodambench/frame.py",768,"operand taken out"],["bench/dodambench/pilot.py",692,"holding statement taken out"],["bench/dodambench/frame.py",180,"condition made false"],["bench/dodambench/frame.py",189,"condition made false"],["bench/dodambench/frame.py",521,"element taken out"],["bench/dodambench/frame.py",470,"condition made false"],["bench/dodambench/frame.py",522,"element taken out"],["bench/dodambench/frame.py",527,"element taken out"],["bench/dodambench/frame.py",628,"refusal taken out"],["bench/dodambench/frame.py",622,"condition made true"],["bench/dodambench/frame.py",162,"condition made true"],["bench/dodambench/frame.py",186,"condition made true"],["bench/dodambench/frame.py",1092,"shape made a wildcard"],["bench/dodambench/frame.py",117,"element taken out"],["bench/dodambench/frame.py",125,"condition made true"]]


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

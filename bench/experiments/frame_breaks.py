"""Break the frame by machine, one place at a time, and see a test fail.

The rule, fixed before any run and applied by this script, so that nobody picks the places:
- In bench/dodambench/frame.py:
  - every refusal is taken out: every raise, and every return of a refusal (a return of _shim_refuse(...) or
    usage(...), and a return of the refusing exit code 2);
  - every condition is made true, and made false: the test of every if, elif and while, of every conditional
    expression, of every if in a comprehension and of every assert; every call of any or all; and every comparison,
    boolean operation or "not" that a function returns (a test that is a constant is left as it is);
  - every part of every boolean operation is taken out, one at a time;
  - every element of every tuple, list or set of strings, and every entry of every dictionary with keys that are
    strings, written at the top of the module, is taken out, one at a time;
  - every raw string (the repository writes its patterns as raw strings) is made a pattern that matches anything;
  - every keyword argument given as True or False is turned round.
  The test that the module is run as a program (`if __name__ == "__main__"`) is left as it is: it decides only
  whether the file runs as a program, which no import of the frame is.
- In the three files (frame.py, the pilot and the Gemini job), every call of the frame's environment is taken out:
  None in its place.
- In bench/dodambench/pilot.py and tools/gemini/job.py, what holds the frame is taken out. The names that hold it are
  `frame`, every function of the file that names one of them, every name bound (by assignment, `with ... as`, or
  `for`) from a call, an attribute or an element of one of them, and every name that one of them is put into (by
  append, add, extend, insert or update), to a fixed point over the file. Every simple statement that names one of
  them is taken out; every `with` whose context names one of them gets an empty context in its place.
Each break is put into a copy of the repository, alone, and the tests that stand for its file run there. A break
under which they all pass survives; a break under which they do not end within their time is caught (they would not
end in the check either). The run prints every break, its line and, where it was not caught, the whole output.

    python experiments/frame_breaks.py --list            # the breaks the rule finds
    python experiments/frame_breaks.py --part 1/9        # run one part of them

It runs in the automatic check on a side branch, never on the project's computer."""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FRAME = "bench/dodambench/frame.py"
PILOT = "bench/dodambench/pilot.py"
JOB = "tools/gemini/job.py"
# The files that stand for each file; those whose tests reach only stand-ins come first, so that a break they catch
# ends the run of its tests (-x) before the files that start programs of their own run: the reach file, which runs
# test files in a pytest of its own, and the daemon's file, which takes the real tools, come last.
TESTS = {
    FRAME: ["tests/test_frame_table.py", "tests/test_frame_kinds.py", "tests/test_frame_lines.py", "tests/test_frame.py",
            "tests/test_frame_slots.py", "tests/test_frame_reach.py", "tests/test_frame_daemon.py"],
    PILOT: ["tests/test_frame_table.py", "tests/test_frame_kinds.py", "tests/test_pilot.py", "tests/test_frame_reach.py"],
    JOB: ["tests/test_frame_kinds.py", "tests/test_gemini.py", "tests/test_frame_slots.py"],
}
SECONDS = 900
FILLING = ("append", "add", "extend", "insert", "update")


def _owner(node: ast.AST, parents: dict) -> str:
    while node in parents:
        node = parents[node]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node.name
    return "<module>"


def _span(node: ast.AST) -> tuple[int, int, int, int]:
    return node.lineno, node.col_offset, node.end_lineno, node.end_col_offset


def _segment(lines: list[str], span) -> str:
    a, ac, b, bc = span
    if a == b:
        return lines[a - 1][ac:bc]
    return lines[a - 1][ac:] + "".join(lines[a:b - 1]) + lines[b - 1][:bc]


def _break(file: str, function: str, kind: str, lines: list[str], span, put: str) -> dict:
    return {"file": file, "line": span[0], "function": function, "kind": kind, "span": list(span),
            "find": _segment(lines, span), "put": put}


def _statement_out(node: ast.stmt) -> tuple[tuple, str]:
    """A statement replaced by pass, keeping the number of lines."""
    return _span(node), "pass" + "\n" * (node.end_lineno - node.lineno)


def _read(file: str):
    source = (REPO / file).read_text(encoding="utf-8")
    tree = ast.parse(source)
    return source.splitlines(keepends=True), tree, {child: node for node in ast.walk(tree)
                                                    for child in ast.iter_child_nodes(node)}


def _main_guard(node: ast.AST) -> bool:
    """The test that the module is run as a program: `if __name__ == "__main__"`."""
    test = getattr(node, "test", None)
    return isinstance(node, ast.If) and isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and \
        test.left.id == "__name__" and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq) and \
        len(test.comparators) == 1 and isinstance(test.comparators[0], ast.Constant) and \
        test.comparators[0].value == "__main__"


def frame_breaks(file: str = FRAME) -> list[dict]:
    lines, tree, parents = _read(file)
    found = []

    def made(node: ast.expr) -> None:
        if isinstance(node, ast.Constant):
            return
        for value, kind in (("True", "condition made true"), ("False", "condition made false")):
            found.append(_break(file, _owner(node, parents), kind, lines, _span(node), f"({value})"))

    for node in ast.walk(tree):
        function = _owner(node, parents)
        refusing_return = isinstance(node, ast.Return) and node.value is not None and (
            (isinstance(node.value, ast.Call) and getattr(node.value.func, "id", "") in ("_shim_refuse", "usage"))
            or (isinstance(node.value, ast.Constant) and node.value.value == 2))
        if isinstance(node, ast.Raise) or refusing_return:
            span, put = _statement_out(node)
            found.append(_break(file, function, "refusal taken out", lines, span, put))
        if isinstance(node, (ast.If, ast.While, ast.IfExp, ast.Assert)) and not _main_guard(node):
            made(node.test)
        elif isinstance(node, ast.comprehension):
            for test in node.ifs:
                made(test)
        elif isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("any", "all"):
            made(node)
        elif isinstance(node, ast.Return) and (isinstance(node.value, (ast.Compare, ast.BoolOp)) or (
                isinstance(node.value, ast.UnaryOp) and isinstance(node.value.op, ast.Not))):
            made(node.value)
        if isinstance(node, ast.BoolOp):
            for i in range(len(node.values)):
                rest = node.values[:i] + node.values[i + 1:]
                put = ast.unparse(rest[0] if len(rest) == 1 else ast.BoolOp(op=node.op, values=rest))
                found.append(_break(file, function, "operand taken out", lines, _span(node), f"({put})"))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and \
                _segment(lines, _span(node))[:2] in ('r"', "r'"):
            grouped = re.search(r"\((?!\?)", node.value)
            wildcard = 'r"(.+)"' if grouped else 'r".*"'
            if _segment(lines, _span(node)) != wildcard:  # a pattern that already matches anything is left as it is
                found.append(_break(file, function, "shape made a wildcard", lines, _span(node), wildcard))
        if isinstance(node, ast.keyword) and isinstance(node.value, ast.Constant) and \
                isinstance(node.value.value, bool):
            found.append(_break(file, function, "keyword turned round", lines, _span(node),
                                f"{node.arg}={not node.value.value}"))
    for statement in tree.body:
        if not isinstance(statement, (ast.Assign, ast.AnnAssign)) or statement.value is None:
            continue
        for node in ast.walk(statement.value):
            if isinstance(node, (ast.Tuple, ast.List, ast.Set)) and node.elts and all(
                    isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
                for i in range(len(node.elts)):
                    smaller = type(node)(elts=node.elts[:i] + node.elts[i + 1:], ctx=ast.Load()) \
                        if not isinstance(node, ast.Set) else ast.Set(elts=node.elts[:i] + node.elts[i + 1:])
                    found.append(_break(file, "<module>", "element taken out", lines, _span(node.elts[i]),
                                        "") | {"span": list(_span(node)), "find": _segment(lines, _span(node)),
                                               "put": ast.unparse(smaller) if smaller.elts or
                                               not isinstance(node, ast.Set) else "set()"})
            if isinstance(node, ast.Dict) and node.keys and all(
                    isinstance(k, ast.Constant) and isinstance(k.value, str) for k in node.keys):
                for i in range(len(node.keys)):
                    smaller = ast.Dict(keys=node.keys[:i] + node.keys[i + 1:], values=node.values[:i] + node.values[i + 1:])
                    found.append(_break(file, "<module>", "element taken out", lines, _span(node.keys[i]), "")
                                 | {"span": list(_span(node)), "find": _segment(lines, _span(node)),
                                    "put": ast.unparse(smaller)})
    return found


def environment_breaks(file: str) -> list[dict]:
    """Every call of the frame's environment, taken out: None in its place (as the keyword's value, where it is
    one)."""
    lines, tree, parents = _read(file)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and "tool_env" in (getattr(node.func, "id", ""), getattr(node.func, "attr", "")):
            above = parents.get(node)
            if isinstance(above, ast.keyword):
                found.append(_break(file, _owner(node, parents), "environment taken out", lines, _span(above),
                                    f"{above.arg}=None"))
            else:
                found.append(_break(file, _owner(node, parents), "environment taken out", lines, _span(node), "None"))
    return found


def _names(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _source(node: ast.AST) -> set[str]:
    """The names a value comes from: what is called, looked into or taken an element of (not what is passed)."""
    while isinstance(node, (ast.Call, ast.Attribute, ast.Subscript, ast.Await)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return {node.id} if isinstance(node, ast.Name) else set()


def _bound(node: ast.AST) -> tuple[set[str], set[str]]:
    """The names a node binds or fills, and the names their value comes from."""
    if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return set().union(*[_names(t) for t in targets]), _source(node.value)
    if isinstance(node, ast.withitem) and node.optional_vars is not None:
        return _names(node.optional_vars), _source(node.context_expr)
    if isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
        return _names(node.target), _source(node.iter)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in FILLING and \
            isinstance(node.func.value, ast.Name):
        return {node.func.value.id}, set().union(*[_source(a) | _names(a) for a in node.args]) if node.args else set()
    return set(), set()


SIMPLE = (ast.Expr, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Return, ast.Raise, ast.Assert, ast.Delete)


def holding_breaks(file: str) -> list[dict]:
    """What holds the frame, taken out: see the rule at the top."""
    lines, tree, parents = _read(file)
    functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    holding = {"frame"}
    while True:
        more = {f.name for f in functions if _names(f) & holding}
        for node in ast.walk(tree):
            names, comes_from = _bound(node)
            if comes_from & holding:
                more |= names
        if more <= holding:
            break
        holding |= more
    found = []
    for node in ast.walk(tree):
        if isinstance(node, SIMPLE) and _names(node) & holding and _owner(node, parents) != "<module>":
            span, put = _statement_out(node)
            found.append(_break(file, _owner(node, parents), "holding statement taken out", lines, span, put))
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if _names(item.context_expr) & holding:
                    found.append(_break(file, _owner(node, parents), "batch made empty", lines,
                                        _span(item.context_expr), '__import__("contextlib").nullcontext()'))
    return found


def breaks() -> list[dict]:
    """Every break the rule finds, in a fixed order."""
    found = (frame_breaks() + environment_breaks(FRAME) + environment_breaks(PILOT) + environment_breaks(JOB)
             + holding_breaks(PILOT) + holding_breaks(JOB))
    # one place reached by two ways of the rule (a call of any or all that is the test of an if) is broken once
    once = {(b["file"], tuple(b["span"]), b["kind"], b["put"]): b for b in reversed(found)}
    return sorted(once.values(), key=lambda b: (b["file"], b["span"], b["kind"], b["put"]))


def apply(copy: Path, brk: dict) -> None:
    path = copy / brk["file"]
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    a, ac, b, bc = brk["span"]
    if _segment(lines, brk["span"]) != brk["find"]:
        raise SystemExit(f"the break at line {a} of {brk['file']} does not find its text")
    head, tail = lines[a - 1][:ac], lines[b - 1][bc:]
    lines[a - 1:b] = [head + brk["put"] + tail]
    path.write_text("".join(lines), encoding="utf-8")
    compile("".join(lines), str(path), "exec")  # a break that does not compile is a fault of the rule, not a catch


def _copy(where: Path) -> Path:
    """The repository's tracked files in a folder of their own, with the installed Harbor beside them as a link."""
    copy = where / "repo"
    listed = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z"], capture_output=True, check=True).stdout
    for name in listed.decode("utf-8").split("\0"):
        if name and (REPO / name).is_file():
            (copy / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / name, copy / name)
    if (REPO / "bench" / ".harbor-venv").is_dir():
        (copy / "bench" / ".harbor-venv").symlink_to(REPO / "bench" / ".harbor-venv")
    subprocess.run(["git", "init", "-q", str(copy)], check=True)
    subprocess.run(["git", "-C", str(copy), "add", "-A"], check=True)
    return copy


NO_TEST_FAILED = "ended with 1, no test failed"


def verdict_of(code: int | None, out: str) -> str:
    """A break is caught when a test failed or a test's error was said (pytest's exit 1 with a FAILED or an ERROR line),
    or when the tests did not end in their time. A process that ended with 1 and named neither was not failed by a test
    (the suite's guard fails the run at its end, for one): its verdict says so, and it is not caught."""
    if code == 0:
        return "SURVIVES"
    if code is None:
        return "caught: the tests did not end in their time"
    if code == 1:
        named = any(line.startswith(("FAILED", "ERROR")) for line in out.splitlines())
        return "caught" if named else NO_TEST_FAILED
    return "the check itself failed"


def kept_output(verdict: str, out: str) -> str:
    """Of a caught break the lines of what failed and the last line; of every other verdict the whole output."""
    lines = out.strip().splitlines()
    if verdict != "caught" or "warning" in (lines[-1] if lines else ""):
        return out
    return "\n".join([line for line in lines if line.startswith(("FAILED", "ERROR"))] + lines[-1:])


def run_one(brk: dict | None, file: str) -> dict:
    """The tests that stand for the file, in a copy with the break put in (none: the copy as it is)."""
    started = time.monotonic()
    # a program a test left behind may still write into the copy while it is removed: what cannot be removed is left
    # to the runner, and is no verdict
    with tempfile.TemporaryDirectory(prefix="dodam-breaks-", ignore_cleanup_errors=True) as where:
        copy = _copy(Path(where))
        if brk is not None:
            apply(copy, brk)
        env = {**os.environ, "PYTHONPYCACHEPREFIX": str(Path(where) / "pycache"), "PYTHONUNBUFFERED": "1"}
        proc = subprocess.Popen([sys.executable, "-m", "pytest", "-q", "-x", "-rfE", "-p", "no:cacheprovider",
                                 f"--basetemp={Path(where) / 'base'}", *TESTS[file]],
                                cwd=copy / "bench", env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, start_new_session=True)
        try:
            out, _ = proc.communicate(timeout=SECONDS)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            out, _ = proc.communicate()
            code = None
        try:  # what the tests left in their session ends with them, before the copy is removed
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    verdict = verdict_of(code, out)
    kept = kept_output(verdict, out)
    head = {k: brk[k] for k in ("file", "line", "function", "kind", "find")} if brk else {
        "file": file, "line": 0, "function": "", "kind": "nothing taken out", "find": ""}
    return {**head, "verdict": verdict, "seconds": round(time.monotonic() - started, 1), "output": kept}


def main(argv: list[str]) -> int:
    found = breaks()
    if argv == ["--list"]:
        print(json.dumps([{k: b[k] for k in ("file", "line", "function", "kind", "find")} for b in found], indent=1))
        print(f"{len(found)} breaks", file=sys.stderr)
        return 0
    if len(argv) != 2 or argv[0] != "--part":
        print(json.dumps({"refused": True, "message": "frame_breaks.py --list | --part K/N"}), file=sys.stderr)
        return 2
    index, parts = (int(n) for n in argv[1].split("/"))
    mine = found[index - 1::parts]
    # first the tests of each file of this part in a copy with nothing taken out: they must pass, or no break of the
    # part is judged
    for file in sorted({b["file"] for b in mine}):
        base = run_one(None, file)
        print(f"nothing taken out        {base['seconds']:6.1f}s  {file}: {base['verdict']}", flush=True)
        if base["verdict"] != "SURVIVES":
            print(base["output"], flush=True)
            print(json.dumps({"part": argv[1], "refused": True, "reason": "the tests do not pass with nothing taken out",
                              "file": file}), flush=True)
            return 2
    results = []
    for brk in mine:
        result = run_one(brk, brk["file"])
        results.append(result)
        print(f"{result['verdict']:24} {result['seconds']:6.1f}s  {result['file']}:{result['line']} {result['kind']} "
              f"in {result['function']}: {result['find'].strip()[:120]}", flush=True)
        print("\n".join("    | " + line for line in result["output"].splitlines()), flush=True)
    left = [{k: r[k] for k in ("file", "line", "function", "kind", "find", "verdict")}
            for r in results if not r["verdict"].startswith("caught")]
    print(json.dumps({"part": argv[1], "breaks": len(results), "of": len(found), "caught": len(results) - len(left),
                      "not_caught": left}, indent=1))
    return 1 if left else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

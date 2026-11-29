"""Breaks, by machine, every statement that refuses and every condition that decides in how the check of the
protections cuts its list into parts and reads its arguments, one break at a time, and runs the tests of the parts
against each: a break they do not catch is printed as SURVIVED and fails the job.

    python break_parts.py [LIMIT]

It runs in a checkout on a runner of the automatic check; it changes bench/experiments/check_protections.py in that
checkout and puts it back after every break. The first break is no break at all (the file as ast writes it back):
the tests must pass on it, or nothing that follows shows anything; its seconds, twice, are the bound of each break.
A break ends in one of three classes, as in the commit check's breaking script: caught, when a test failed on an
assertion; not settled, by its cause (time: it met its bound; an error, with no test failing on an assertion; or the
tests did not load); not caught, when every test passed, which fails the job. Each break that does not settle is
listed with its seconds.
"""
import ast
import copy
import os
import resource
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "bench/experiments/check_protections.py"
TESTS = ["tests/test_protection_parts.py"]
UNBROKEN_LIMIT = 300   # seconds for the run with nothing broken; its own seconds set the bound of every break
SWAP = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt,
        ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}
OPS = {ast.Mod: ast.FloorDiv, ast.Add: ast.Sub, ast.Sub: ast.Add}
STRINGS = {"big": "little", "utf-8": "utf-16-be", "--part": "--parts", "--second-lines": "--second-line", "--": "-",
           "part": "parts", "second lines": "second line"}
# "words" names the third way of asking and is compared nowhere: a break of it changes nothing
# the pattern of a part, broken by hand in the ways a reading of it could go wrong; each is a break of its own
PATTERNS = ["([0-9]+)/([0-9]+)", "(0|[1-9][0-9]*)/(0|[1-9][0-9]*).*", "(0|[1-9]\\d*)/(0|[1-9]\\d*)",
            "([1-9][0-9]*)/([1-9][0-9]*)"]


def deciding(statement):
    """In main, the statements that read the arguments and choose a part: the call of arguments() with its refusal,
    and the two conditions on what was asked."""
    text = ast.unparse(statement)
    return (isinstance(statement, ast.Try) and "arguments(argv)" in text) or (
        isinstance(statement, ast.If) and ast.unparse(statement.test) in ("asked == 'second lines'", "asked == 'part'"))


def in_scope(tree):
    """The nodes of part_of and arguments, the deciding statements of main and the bound of its run with nothing
    taken out, with the function each belongs to."""
    for top in tree.body:
        if isinstance(top, ast.FunctionDef) and top.name in ("part_of", "arguments"):
            for node in ast.walk(top):
                yield top.name, node
        if isinstance(top, ast.FunctionDef) and top.name == "main":
            for statement in top.body:
                if deciding(statement):
                    for node in ast.walk(statement):
                        yield top.name, node
            for node in ast.walk(top):
                if isinstance(node, ast.keyword) and node.arg == "timeout":
                    yield top.name, node


def breaks(source):
    """Every break, as (what, the module's text with it)."""
    tree = ast.parse(source)
    found = [("nothing broken", ast.unparse(tree))]
    places = list(in_scope(tree))
    # the numbers inside the text of a message (such as which word it names) decide nothing
    in_messages = {id(inner) for _, node in places if isinstance(node, ast.JoinedStr) for inner in ast.walk(node)}
    for index, (function, node) in enumerate(places):
        def made(change, what):
            broken = copy.deepcopy(tree)
            target = [n for _, n in in_scope(broken)][index]
            change(target)
            found.append((f"{function}:{getattr(node, 'lineno', None) or node.iter.lineno} {what}", ast.unparse(broken)))
        if isinstance(node, ast.If) or isinstance(node, ast.While):
            test = ast.unparse(node.test)
            made(lambda n: setattr(n, "test", ast.UnaryOp(ast.Not(), n.test)), f"condition negated: {test}")
            if isinstance(node, ast.If):
                made(lambda n: setattr(n, "test", ast.Constant(False)), f"condition never holds: {test}")
                made(lambda n: setattr(n, "test", ast.Constant(True)), f"condition always holds: {test}")
        if isinstance(node, ast.IfExp):
            made(lambda n: setattr(n, "test", ast.UnaryOp(ast.Not(), n.test)), f"choice negated: {ast.unparse(node.test)}")
        if isinstance(node, ast.comprehension):
            for i, cond in enumerate(node.ifs):
                made(lambda n, i=i: n.ifs.__setitem__(i, ast.UnaryOp(ast.Not(), n.ifs[i])), f"filter negated: {ast.unparse(cond)}")
                made(lambda n, i=i: n.ifs.__setitem__(i, ast.Constant(True)), f"filter dropped: {ast.unparse(cond)}")
        if isinstance(node, ast.Compare):
            for i, op in enumerate(node.ops):
                if type(op) in SWAP:
                    made(lambda n, i=i: n.ops.__setitem__(i, SWAP[type(n.ops[i])]()),
                         f"comparison turned: {ast.unparse(node)}")
        if isinstance(node, ast.BoolOp):
            made(lambda n: setattr(n, "op", ast.Or() if isinstance(n.op, ast.And) else ast.And()),
                 f"and and or swapped: {ast.unparse(node)}")
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            made(lambda n: setattr(n, "op", OPS[type(n.op)]()), f"operator turned: {ast.unparse(node)}")
        if isinstance(node, ast.Constant) and type(node.value) is int and id(node) not in in_messages:
            for step in (1, -1):
                made(lambda n, step=step: setattr(n, "value", n.value + step), f"number {node.value} made {node.value + step}")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in STRINGS:
            made(lambda n: setattr(n, "value", STRINGS[n.value]), f"text {node.value!r} made {STRINGS[node.value]!r}")
        for field in ("body", "orelse", "handlers", "finalbody"):
            statements = getattr(node, field, None)
            for i, statement in enumerate(statements if isinstance(statements, list) else []):
                body = getattr(node, field)
                says_before_it_ends = (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call)
                                       and ast.unparse(statement.value.func) == "print" and i + 1 < len(body)
                                       and isinstance(body[i + 1], ast.Return))
                if isinstance(statement, (ast.Raise, ast.Return, ast.Continue)) or says_before_it_ends:
                    made(lambda n, field=field, i=i: getattr(n, field).__setitem__(i, ast.Pass()),
                         f"statement taken out: {ast.unparse(statement)[:90]}")
        if isinstance(node, ast.keyword) and node.arg == "timeout":
            made(lambda n: setattr(n, "value", ast.Constant(None)), "the bound taken off the run with nothing taken out")
    for top in tree.body:
        if isinstance(top, ast.Assign) and [ast.unparse(t) for t in top.targets] == ["UNBROKEN_HANGS"]:
            for value in (top.value.value + 1, top.value.value - 1, 900):
                broken = copy.deepcopy(tree)
                next(t for t in broken.body if isinstance(t, ast.Assign) and ast.unparse(t.targets[0]) == "UNBROKEN_HANGS").value = ast.Constant(value)
                found.append((f"module:{top.lineno} UNBROKEN_HANGS made {value}", ast.unparse(broken)))
        if isinstance(top, ast.Assign) and [ast.unparse(t) for t in top.targets] == ["PART"]:
            for pattern in PATTERNS:
                broken = copy.deepcopy(tree)
                call = next(t for t in broken.body if isinstance(t, ast.Assign) and ast.unparse(t.targets[0]) == "PART").value
                call.args[0] = ast.Constant(pattern)
                found.append((f"module:{top.lineno} the pattern of a part made {pattern!r}", ast.unparse(broken)))
    return found


ASSERTIONS = ("AssertionError", "Failed")   # what a test raises when it fails on what it asserts (Failed: pytest.fail)
MEMORY = 2 * 1024 ** 3


def bound_memory():
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))


def kind_of(element):
    """The kind of exception a test ended on, from pytest's report: its message begins with the exception's name and a
    colon ("AssertionError: ...", "Failed: ...", "KeyError: ..."), or with "assert " where the assertion has no message
    of its own."""
    message = (element.get("message") or "").strip()
    if message.startswith("assert "):
        return "AssertionError"
    return message.split(":", 1)[0].strip().rsplit(".", 1)[-1] or (element.get("type") or "").rsplit(".", 1)[-1]


def run_tests(limit, failfast=True):
    """Runs the tests of the parts once: (class, cause, seconds, the failures as (test, type of exception))."""
    with tempfile.TemporaryDirectory(prefix="dodam-break-") as where:
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPYCACHEPREFIX": f"{where}/pyc"}
        report = Path(where) / "report.xml"
        started = time.monotonic()
        # a process group of its own, ended whole at its bound and after it ends: the tests start processes that hold
        # the output for 30 seconds, and a break can loop
        process = subprocess.Popen([sys.executable, "-B", "-m", "pytest", "-q", *(["-x"] if failfast else []),
                                    "-p", "no:cacheprovider", f"--basetemp={where}/tmp", f"--junitxml={report}", *TESTS],
                                   cwd=ROOT / "bench", env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, start_new_session=True, preexec_fn=bound_memory)
        try:
            said, _ = process.communicate(timeout=limit)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            return "not settled", "time", round(time.monotonic() - started, 1), [], ""
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        took = round(time.monotonic() - started, 1)
        failures, errors, count = [], [], 0
        if report.exists():
            for case in ET.parse(report).getroot().iter("testcase"):
                count += 1
                name = f"{case.get('classname')}::{case.get('name')}"
                for failure in case.findall("failure"):
                    failures.append((name, kind_of(failure)))
                for error in case.findall("error"):
                    errors.append((name, "error: " + kind_of(error)))
    if process.returncode == 0 and count > 0 and not failures and not errors:
        return "not caught", None, took, [], said
    if any(kind in ASSERTIONS for _, kind in failures):
        return "caught", None, took, failures + errors, said
    if failfast and (failures or errors):
        return run_tests(limit, failfast=False)   # something else stopped the run first: look for an assertion
    return "not settled", "an error" if count else "did not load", took, failures + errors, said


def main(argv):
    original = TOOL.read_text(encoding="utf-8")
    found = breaks(original)
    if argv:
        found = found[:int(argv[0])]
    results = []
    try:
        TOOL.write_text(found[0][1] + "\n", encoding="utf-8")
        verdict, cause, unbroken, failures, said = run_tests(UNBROKEN_LIMIT, failfast=False)
        print(f"BREAK   0 {'control passes' if verdict == 'not caught' else 'CONTROL FAILS':16} {unbroken:5.1f}s  "
              f"nothing broken  ::  {verdict} {cause or ''} {failures[:3]}", flush=True)
        if verdict != "not caught":
            print(said[-6000:], flush=True)
            print("BREAKS none run: the tests do not pass with nothing broken", flush=True)
            return 1
        limit = 2 * unbroken
        print(f"BOUND {limit:.1f}s for each break: twice the seconds with nothing broken", flush=True)
        for number, (what, text) in enumerate(found[1:], start=1):
            TOOL.write_text(text + "\n", encoding="utf-8")
            verdict, cause, took, failures, said = run_tests(limit)
            results.append((verdict, cause, what))
            first = next((f"{name} {kind}" for name, kind in failures if kind in ASSERTIONS), None) or (failures[:1] or "")
            print(f"BREAK {number:3d} {verdict + (f' ({cause})' if cause else ''):16} {took:5.1f}s  {what}  ::  {first}",
                  flush=True)
            if verdict != "caught":
                print(said[-6000:], flush=True)
    finally:
        TOOL.write_text(original, encoding="utf-8")
    kinds = {}
    for verdict, cause, _ in results:
        key = verdict + (f" ({cause})" if cause else "")
        kinds[key] = kinds.get(key, 0) + 1
    print(f"BREAKS {len(results)}: " + ", ".join(f"{key} {n}" for key, n in sorted(kinds.items())), flush=True)
    for verdict, cause, what in results:
        if verdict != "caught":
            print(f"{verdict.upper()}{f' ({cause})' if cause else ''}: {what}", flush=True)
    return 1 if any(verdict == "not caught" for verdict, _, _ in results) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

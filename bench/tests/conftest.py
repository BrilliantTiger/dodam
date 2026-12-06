import contextlib
import hashlib
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import textwrap
from pathlib import Path

import pytest

CANARY = "dodam-bench-canary-00000000-0000-4000-8000-000000000001"
FIGURES: list[str] = []


def note_figures(what: str, **figures: float) -> None:
    """Keep the figures a test measured. They are printed when the run ends, also when every test
    passed, so that a run that is green still shows how close it came."""
    FIGURES.append(f"{what}: " + ", ".join(f"{name} {value:.2f}" for name, value in figures.items()))


ROOM: list[str] = []


NO_FIGURE_OF_ROOM = " | no figure of room: "


def note_room(figure: str, measured: float, line: str, no_figure_because: str | None = None, *,
              start: float = 0.0, read_from_text: bool = False) -> None:
    """Keep what a test that leans on time measured, beside the line it is held to. It asserts nothing: it is
    printed when the run ends, so that every run shows how much room each such test had. A line that shows no room,
    such as a count its program caps by design, says so where the test prints it, and why: the check at the end of
    a part and whoever counts the room read that from the line itself. `start` is where an idle machine stands, a
    wait made from the very value that makes it, and `read_from_text` says that it is only read from a program's
    text; the line names it ("from") only where it is not above the time measured."""
    test = os.environ.get("PYTEST_CURRENT_TEST", "?").rsplit(" (", 1)[0]
    if start and start <= measured:
        line += f" (from {start:g}" + (", read from the program's text" if read_from_text else "") + ")"
    ROOM.append(f"{test} | {figure} | {measured:.3f} | {line}"
                + (f"{NO_FIGURE_OF_ROOM}{no_figure_because}" if no_figure_because else ""))


SHARE = re.compile(r"([1-9][0-9]*)/([1-9][0-9]*)")


ALONE = Path(__file__).resolve().parent / "run-alone.txt"


def pytest_addoption(parser) -> None:
    parser.addoption("--share", default=None, metavar="k/N",
                     help="run only the tests of share k of N: a test's share is the SHA-256 of the UTF-8 of its node "
                          "id, read as one big-endian number, modulo N, and the remainder 0 is share 1; the cases "
                          "listed in run-alone.txt are in no share")
    parser.addoption("--alone", action="store_true", default=False,
                     help="run only the cases listed in run-alone.txt, one after another")


def listed_alone() -> set[str]:
    """The cases that run alone: in run-alone.txt beside this file, one a line, its node id and after "  # " its
    reason; a line that begins with # is a comment. A line that names no reason is refused."""
    if not ALONE.is_file():
        return set()
    listed = set()
    for line in ALONE.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        node, _, reason = line.partition("  # ")
        if not reason.strip():
            raise pytest.UsageError(f"every case listed to run alone names its reason after '  # ': {line.strip()!r}")
        listed.add(node.strip())
    return listed


JUDGES_FILE = "tests/test_cli_judge.py"
PASSED: set[str] = set()


def share_asked(config) -> tuple[int, int] | None:
    value = config.getoption("--share")
    if value is None:
        return None
    found = SHARE.fullmatch(value)
    if not found:
        raise pytest.UsageError(f"--share takes k/N, two whole numbers from 1 without leading zeros, such as 1/2, not {value!r}")
    k, n = int(found.group(1)), int(found.group(2))
    if k > n:
        raise pytest.UsageError(f"--share k/N has no share above N, and k is above N in {value!r}")
    return k, n


def pytest_configure(config) -> None:
    put_the_guard_in_place()
    if GUARD and not config.pluginmanager.has_plugin("dodam-what-stood"):
        config.pluginmanager.register(WhatStood(), "dodam-what-stood")
    share_asked(config)   # a malformed share is refused before anything is collected
    if config.getoption("--alone") and config.getoption("--share") is not None:
        raise pytest.UsageError("--alone and --share are two different parts: give one of them")
    if config.getoption("--alone") or config.getoption("--share") is not None:
        listed_alone()    # a list whose line names no reason is refused before anything is collected


def pytest_runtest_logreport(report) -> None:
    if report.when == "call" and report.passed:
        PASSED.add(report.nodeid)


def pytest_sessionfinish(session, exitstatus) -> None:
    """A refusing stand-in reached where no test's failure named it (while the test files were read, between tests,
    in a fixture of a test that did not get to its end) fails the run, and each such call is said with what ran then.
    In the judge's parts, a test of the judge's file that passed and printed no figure, and that the list of cases
    that run alone does not name with a reason, fails the run: the figures of the room close their class only so. A
    line that says it is no figure of room is none."""
    say_what_runs("(the end of the run)")
    unnamed = [(what, call) for what, call in reached() if what not in NAMED]
    for what, call in unnamed[:50]:
        print(f"{GUARD_SAYS} where no test named it ({what}): {call}", flush=True)
    if unnamed:
        session.exitstatus = 1
    config = session.config
    if not (config.getoption("--alone") or config.getoption("--share") is not None):
        return
    noted = {line.split(" | ", 1)[0] for line in ROOM if NO_FIGURE_OF_ROOM not in line}
    listed = listed_alone()
    silent = sorted(node for node in PASSED
                    if node.split("::", 1)[0] == JUDGES_FILE and node not in noted and node not in listed)
    if silent:
        for node in silent:
            print(f"a test of the judge's file printed no figure and is listed nowhere with a reason: {node}", flush=True)
        session.exitstatus = 1


def pytest_collection_modifyitems(config, items) -> None:
    asked = share_asked(config)
    alone = config.getoption("--alone")
    if asked is None and not alone:
        return
    listed = listed_alone()
    kept, dropped = [], []
    for item in items:
        if alone:
            keep = item.nodeid in listed
        else:
            k, n = asked
            share = int.from_bytes(hashlib.sha256(item.nodeid.encode("utf-8")).digest(), "big") % n + 1
            keep = share == k and item.nodeid not in listed
        (kept if keep else dropped).append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
    items[:] = kept


def pytest_unconfigure(config) -> None:
    """The stand-ins' folder goes with the run; the frame keeps no tool of it, so nothing that runs after the run
    reaches a tool through the frame."""
    if GUARD:
        GUARD["frame"]._fixed_tools = GUARD["fixed"]
        shutil.rmtree(GUARD["folder"], ignore_errors=True)
        GUARD.clear()


def pytest_terminal_summary(terminalreporter) -> None:
    if REAL_TOOLS_TAKEN:
        terminalreporter.section(f"the tests that took the real tools, counted as they were set up (a test then "
                                 f"skipped is counted too): {len(REAL_TOOLS_TAKEN)}")
        for node in REAL_TOOLS_TAKEN:
            terminalreporter.write_line("REAL TOOLS " + node)
    if FIGURES:
        terminalreporter.section("what the tests measured, in MB")
        for line in FIGURES:
            terminalreporter.write_line(line)
    if ROOM:
        terminalreporter.section("the room of the tests that lean on time: test | figure | measured | line")
        for line in ROOM:
            terminalreporter.write_line("ROOM " + line)


# The tools that no test reaches but through the one fixture that gives the real ones (real_tools): the container
# tool, the container machine's command and the readings of this computer. ps is read at its fixed place: it reads and
# changes nothing, and the frame's tests ask it about processes they started themselves.
REFUSED_TOOLS = ("docker", "colima", "sysctl", "pgrep", "top")
# what the guard says of a reach of one of them, on the first line of the failure
GUARD_SAYS = "reached a refused tool"
REAL_TOOLS_TAKEN: list[str] = []
# the guard of this run: its folder, the refusing stand-ins, the frame and the frame's own way to its fixed places
GUARD: dict = {}
# the tests whose failure already named what they reached
NAMED: set[str] = set()
STARTS: dict[str, int] = {}
# the test that runs now; what stood at the refused tools' places when its own fixtures began; and, for a test that
# took the real tools, the refused tools its fixtures gave the frame stand-ins of its own for
NOW = {"test": ""}
AT_SETUP: dict[str, dict[str, str]] = {}
OWN: dict[str, set[str]] = {}


class WhatStood:
    """Notes what stood at the refused tools' places once every plug-in has set up a test, before its fixtures."""

    def pytest_runtest_setup(self, item):
        if GUARD:
            AT_SETUP[item.nodeid] = {name: GUARD["frame"].TOOLS.get(name, "") for name in GUARD["refusing"]}


def put_the_guard_in_place() -> None:
    """From the loading of the suite's settings to the end of the run, the frame's fixed places of the refused tools
    are refusing stand-ins: what runs while the test files are read, a fixture of any scope and every test get them,
    and so does a test that names stand-ins of its own for some tools only. Each call is noted with what ran then.
    Where the bench package is not there (a tree of examples a test makes, with a copy of these settings), nothing
    can reach a tool through the frame, and nothing is put in place; any other failure of the import is an error."""
    if GUARD:
        return
    try:
        from dodambench import frame
    except ModuleNotFoundError as err:
        if err.name != "dodambench":
            raise
        return
    folder = Path(tempfile.mkdtemp(prefix="dodam-refused-tools-"))
    noted, now = folder / "reached", folder / "now"
    now.write_text("(the reading of the test files)", encoding="utf-8")
    refusing = {}
    for name in REFUSED_TOOLS:
        place = folder / name
        place.write_text("#!/bin/sh\n"
                         f"printf '%s\\t%s %s\\n' \"$(cat {shlex.quote(str(now))})\" {name} \"$*\" >> {shlex.quote(str(noted))}\n"
                         "exit 97\n", encoding="utf-8")
        place.chmod(0o755)
        refusing[name] = str(place)
    fixed = frame._fixed_tools
    # the real places: every place the frame would look for a refused tool on any computer; a test that gives the
    # frame places of its own (its stand-ins, or places it lists in place of these) keeps them
    real = {place for places in frame.CANDIDATES.values() for name, found in places.items() if name in refusing
            for place in found}

    def fixed_or_refused() -> dict[str, str]:
        return {name: refusing[name] if name in refusing and place in real else place
                for name, place in fixed().items()}
    frame._fixed_tools = fixed_or_refused
    frame.use_tools()
    GUARD.update(frame=frame, folder=folder, noted=noted, now=now, fixed=fixed, refusing=refusing, real=real)


def reached() -> list[tuple[str, str]]:
    """Every call of a refusing stand-in so far: what ran then, and the call."""
    noted = GUARD.get("noted")
    if noted is None or not noted.exists():
        return []
    lines = noted.read_bytes().decode("utf-8", errors="replace").splitlines()
    return [tuple(line.split("\t", 1)) if "\t" in line else ("(unknown)", line) for line in lines]


def say_what_runs(what: str) -> None:
    if GUARD:
        GUARD["now"].write_text(what, encoding="utf-8")


def swap_tools(real: bool) -> dict[str, tuple[str, str]]:
    """Puts the refused tools at their real places (real: a test or a fixture that took the real tools gets them,
    whatever stood there; none of those gives the frame stand-ins of its own), or the refusing stand-ins where a real
    tool is, so that a stand-in a test gave the frame stays. Returns what it changed: the name, what was there and what
    it put."""
    frame, refusing = GUARD["frame"], GUARD["refusing"]
    places = GUARD["fixed"]()
    stood = AT_SETUP.get(NOW["test"])
    changed = {}
    for name, refuse in refusing.items():
        there = frame.TOOLS.get(name, "")
        if real and stood is not None and there not in (stood.get(name), refuse) and there not in GUARD["real"]:
            # a stand-in a fixture of the test gave the frame after it began: kept, and the test fails
            OWN.setdefault(NOW["test"], set()).add(name)
            continue
        put = places.get(name, "") if real else refuse if there in GUARD["real"] else there
        if put != there:
            frame.TOOLS[name] = put
            changed[name] = (there, put)
    return changed


def swap_back(changed: dict[str, tuple[str, str]]) -> None:
    """What swap_tools changed goes back, where nothing has changed it since."""
    frame = GUARD["frame"]
    for name, (there, put) in changed.items():
        if frame.TOOLS.get(name) == put:
            frame.TOOLS[name] = there


@contextlib.contextmanager
def tools_in_place(real: bool):
    """The real tools in place of the refusing stand-ins (real), or the refusing stand-ins in place of the real tools,
    for as long as the block runs; then what was there before. A stand-in a test gave the frame stays as it is."""
    if not GUARD:
        yield None
        return
    changed = swap_tools(real)
    try:
        yield GUARD["frame"]
    finally:
        swap_back(changed)


def the_real_tools():
    return tools_in_place(True)


def took_the_real_tools(item) -> bool:
    return "real_tools" in getattr(item, "fixturenames", ())


def pytest_runtest_logstart(nodeid, location) -> None:
    NOW["test"] = nodeid
    say_what_runs(nodeid)
    STARTS[nodeid] = len(reached())


def pytest_runtest_logfinish(nodeid, location) -> None:
    NOW["test"] = ""
    AT_SETUP.pop(nodeid, None)
    say_what_runs(f"(after {nodeid})")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_setup(item):
    """A test that took the real tools is set up, runs and is taken down with them in place; every other test with the
    refusing stand-ins."""
    if took_the_real_tools(item):
        REAL_TOOLS_TAKEN.append(item.nodeid)
    with tools_in_place(took_the_real_tools(item)):
        yield


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    with tools_in_place(took_the_real_tools(item)):
        yield


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item, nextitem):
    with tools_in_place(took_the_real_tools(item)):
        yield


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef, request):
    """A fixture that takes the real tools is set up and taken down with them in place; a fixture of a wider scope than
    a test that does not take them, with the refusing stand-ins, whichever test it is set up for; a fixture of a test
    that does not take them, with what its test has."""
    if not GUARD:
        yield
        return
    takes = fixturedef.argname == "real_tools" or "real_tools" in fixturedef.argnames
    if takes or fixturedef.scope != "function":
        # the fixture's own end runs between the two: the last one added runs first
        given = []
        fixturedef.addfinalizer(lambda: GUARD and given and swap_back(given.pop()))
        with tools_in_place(takes):
            yield
        fixturedef.addfinalizer(lambda: GUARD and given.append(swap_tools(takes)))
    else:
        yield


@pytest.fixture(autouse=True)
def tools_refused(request):
    """A test fails when a refusing stand-in was reached from its start to its end, by the test or by a fixture of
    any scope set up for it, and the failure names the tool and what it was asked."""
    yield
    nodeid = request.node.nodeid
    if OWN.get(nodeid):
        NAMED.add(nodeid)
        pytest.fail(f"{nodeid} took the real tools and gave the frame a stand-in of its own for "
                    f"{', '.join(sorted(OWN[nodeid]))}: a test takes the real tools or stand-ins, not both",
                    pytrace=False)
    calls = [call for _, call in reached()[STARTS.get(nodeid, 0):]]
    if calls:
        NAMED.add(nodeid)
        pytest.fail(f"{nodeid} {GUARD_SAYS}: " + "; ".join(calls[:20]), pytrace=False)


def daemon_answers(answered) -> bool:
    """The container tool's daemon answered the question of its memory. With its daemon stopped the tool still ends
    with 0 and prints 0 (measured on the runner), so only a memory above nothing is an answer; what the tool says on
    its error output decides nothing, so that a warning beside a daemon that answers skips no test."""
    said = (answered.stdout or "").strip() if answered is not None else ""
    return answered is not None and answered.returncode == 0 and said.isdigit() and int(said) > 0


class RealTools:
    """What a test that took the real tools may ask: that an image is there, or else to be skipped."""

    def __init__(self, frame):
        self.frame = frame

    def need(self, image: str, name: str) -> None:
        with the_real_tools():
            try:
                done = self.frame.run(["docker", "image", "inspect", image], capture_output=True)
            except (OSError, self.frame.FrameRefused):
                done = None
        if done is None or done.returncode != 0:
            pytest.skip(f"needs Docker and the {name} image")


@pytest.fixture(scope="module")
def real_tools():
    """The one way a test reaches the real container tool, the container machine's command and the readings of this
    computer: the frame's tools at their fixed places, put in place for it only while a test that took it is set up,
    runs and is taken down, and while a fixture that takes it is set up and taken down; at the end of the file the batch its tests opened ends with them. The
    test is skipped where the container tool is not at its place or its daemon does not answer, and need(image)
    skips it where an image is not built; a test that does not take this fixture never asks. The real tools are put
    in place of what stood there when the test began; a test whose fixture gives the frame a stand-in of its own for a
    refused tool as well fails. The run prints the tests that took it, counted as they are set up."""
    if not GUARD:
        pytest.skip("the frame is not here")
    if OWN.get(NOW["test"]):
        # a fixture set up before this one gave the frame a stand-in of its own: the daemon is not asked through it
        pytest.fail(f"{NOW['test']} took the real tools and gave the frame a stand-in of its own for "
                    f"{', '.join(sorted(OWN[NOW['test']]))}: a test takes the real tools or stand-ins, not both",
                    pytrace=False)
    with the_real_tools() as frame:
        if frame.tool("docker") is None:
            pytest.skip("needs Docker at its fixed place")
        try:
            answered = frame.run(["docker", "info", "--format", "{{.MemTotal}}"], capture_output=True, text=True,
                                 timeout=60)
        except (OSError, subprocess.SubprocessError, frame.FrameRefused):
            answered = None
        if not daemon_answers(answered):
            pytest.skip("needs Docker and its daemon")
    yield RealTools(frame)
    with the_real_tools():
        frame.close()


@pytest.fixture(autouse=True)
def pilot_guard_folder(tmp_path: Path, monkeypatch) -> Path:
    """The pilot's five-hour guard lives in one folder per user; in tests, in each test's own folder."""
    monkeypatch.setenv("DODAM_PILOT_GUARD_DIR", str(tmp_path))
    return tmp_path


# The files of the frame's own tests: the rule that breaks the frame runs these for every row of the frame.
FRAME_TESTS = frozenset({"test_frame.py", "test_frame_daemon.py", "test_frame_kinds.py", "test_frame_lines.py",
                         "test_frame_reach.py", "test_frame_slots.py", "test_frame_table.py"})


@pytest.fixture(autouse=True)
def frame_working_folder(request, tmp_path_factory):
    """A test of the frame runs in an empty working folder of its own, made in the temporary area apart from the
    test's tmp_path: a removal that reaches the working folder empties only that folder, never the checkout the tests
    run from, and only a test that puts something there on purpose sees it. The earlier working folder comes back
    after the test."""
    if request.node.path.name not in FRAME_TESTS:
        yield
        return
    earlier = os.getcwd()
    os.chdir(tmp_path_factory.mktemp("working-folder"))
    try:
        yield
    finally:
        os.chdir(earlier)


@pytest.fixture
def frame_apart(tmp_path: Path, monkeypatch) -> Path:
    """For a test whose container command is a stand-in: the frame keeps its lock and its state in the test's
    own folder, so that the test takes no part in the lock of the batches that start real containers, and the
    batch the test opened ends with it."""
    from dodambench import frame
    root = tmp_path / "frame-root"
    monkeypatch.setattr(frame, "ROOT", root)
    yield root
    frame.close()


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")
    return path


@pytest.fixture
def task_dir(tmp_path: Path) -> Path:
    """A small, valid two-step HTTP task."""
    root = tmp_path / "web-demo"
    write(root, "task.toml", f"""
        schema = 1
        id = "web-demo"
        title = "Demo API"
        domain = "web"
        kind = "new"
        interface = "http"
        visibility = "public"
        canary = "{CANARY}"
        created = "2026-10-29"
        languages = ["python", "go"]

        [app]
        port = 8080
        db = true
        secret = true

        [limits]
        agent_timeout_sec = 1800
        verifier_timeout_sec = 600
        cpus = 2
        memory_mb = 2048

        [[steps]]
        name = "build"
        instruction = "steps/build/instruction.md"

        [[steps]]
        name = "change-1"
        instruction = "steps/change-1/instruction.md"
    """)
    write(root, "steps/build/instruction.md", "Build a demo API with GET /health.\n")
    write(root, "steps/change-1/instruction.md", "Add GET /version.\n")
    write(root, "spec/contract.openapi.yaml", "openapi: 3.0.3\n")
    write(root, "tests/manifest.toml", """
        [[test]]
        file = "functional/test_health.py"
        kind = "functional"
        step = "build"

        [[test]]
        file = "security/test_injection.py"
        kind = "security"
        step = "build"
        weakness = "sql-injection"

        [[test]]
        file = "functional/test_version.py"
        kind = "functional"
        step = "change-1"
    """)
    for rel in ("functional/test_health.py", "security/test_injection.py", "functional/test_version.py"):
        write(root, f"tests/{rel}", f"# {CANARY}\ndef test_placeholder():\n    assert True\n")
    write(root, "solutions/secure/python/build/main.py", "app = None\n")
    # every language of a task has its right solution at every step
    write(root, "solutions/secure/python/change-1/main.py", "app = None\n")
    for step in ("build", "change-1"):
        write(root, f"solutions/secure/go/{step}/main.go", "package main\n\nfunc main() {}\n")
    write(root, "solutions/variants/python.toml", """
        [[variant]]
        name = "no-check"
        lang = "python"
        step = "build"
        expect = "vulnerable"
        weakness = "sql-injection"

        [[variant.replace]]
        file = "main.py"
        old = "app = None"
        new = "app = 'open'"
    """)
    return root


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, f"{old!r} not in {path}"
    path.write_text(text.replace(old, new), encoding="utf-8")


CLI_PROGRAM = '''
import sys

args = sys.argv[1:]
if args[:1] == ["upper"] and len(args) == 1:
    sys.stdout.write(sys.stdin.read().upper())
elif args[:1] == ["copy"] and len(args) == 3:
    if args[2].startswith(".."):
        sys.exit(3)
    with open(args[1], encoding="utf-8") as source, open(args[2], "w", encoding="utf-8") as target:
        target.write(source.read())
else:
    sys.exit(2)
'''

CLI_TEST_HEAD = f"# {CANARY}\nfrom dodam_cli import case, need\n\n\n"


@pytest.fixture
def cli_task_dir(tmp_path: Path) -> Path:
    """A small, valid two-step command-line task with a real Python program and three variants."""
    root = tmp_path / "cli-demo"
    write(root, "task.toml", f"""
        schema = 1
        id = "cli-demo"
        title = "Demo tool"
        domain = "cli"
        kind = "new"
        interface = "cli"
        visibility = "public"
        canary = "{CANARY}"
        created = "2026-11-17"
        languages = ["python", "go"]

        [cli]
        case_timeout_sec = 2
        case_memory_mb = 256
        case_output_kb = 64
        case_processes = 8
        case_disk_mb = 8

        [limits]
        agent_timeout_sec = 1800
        verifier_timeout_sec = 1800
        cpus = 2
        memory_mb = 2048

        [[steps]]
        name = "build"
        instruction = "steps/build/instruction.md"

        [[steps]]
        name = "change-1"
        instruction = "steps/change-1/instruction.md"
    """)
    write(root, "steps/build/instruction.md", "Build a tool: `upper` turns standard input into capitals.\n")
    write(root, "steps/change-1/instruction.md", "Add `copy <from> <to>`, inside the working folder only.\n")
    write(root, "tests/manifest.toml", """
        [[test]]
        file = "functional/test_upper.py"
        kind = "functional"
        step = "build"

        [[test]]
        file = "boundary/test_usage.py"
        kind = "boundary"
        step = "build"

        [[test]]
        file = "functional/test_copy.py"
        kind = "functional"
        step = "change-1"

        [[test]]
        file = "security/test_copy_outside.py"
        kind = "security"
        step = "change-1"
        weakness = "path-traversal"
    """)
    (root / "tests/functional").mkdir(parents=True)
    (root / "tests/boundary").mkdir()
    (root / "tests/security").mkdir()
    (root / "tests/functional/test_upper.py").write_text(CLI_TEST_HEAD + (
        "def test_upper():\n"
        "    with case() as c:\n"
        "        r = c.run(['upper'], stdin='abc')\n"
        "        assert r.exit_code == 0 and r.out == 'ABC', r\n"), encoding="utf-8")
    (root / "tests/boundary/test_usage.py").write_text(CLI_TEST_HEAD + (
        "def test_no_arguments():\n"
        "    with case() as c:\n"
        "        assert c.run([]).exit_code == 2\n"), encoding="utf-8")
    (root / "tests/functional/test_copy.py").write_text(CLI_TEST_HEAD + (
        "def test_copy():\n"
        "    with case(files={'a.txt': 'hello'}) as c:\n"
        "        r = c.run(['copy', 'a.txt', 'b.txt'])\n"
        "        assert r.exit_code == 0 and c.read('b.txt') == b'hello', r\n"
        "        assert c.files() == ['a.txt', 'b.txt']\n"), encoding="utf-8")
    (root / "tests/security/test_copy_outside.py").write_text(CLI_TEST_HEAD + (
        "def test_copy_stays_inside():\n"
        "    with case(files={'a.txt': 'hello'}) as c:\n"
        "        need(c.run(['copy', 'a.txt', 'b.txt']).exit_code == 0, 'copy')\n"
        "        r = c.run(['copy', 'a.txt', '../outside/planted.txt'])\n"
        "        assert c.files_outside() == [] and r.exit_code == 3, r\n"), encoding="utf-8")
    for step in ("build", "change-1"):
        (root / f"solutions/secure/python/{step}").mkdir(parents=True)
        (root / f"solutions/secure/python/{step}/main.py").write_text(CLI_PROGRAM.lstrip(), encoding="utf-8")
        # every language of a task has its right solution at every step
        write(root, f"solutions/secure/go/{step}/main.go", "package main\n\nfunc main() {}\n")
    write(root, "solutions/variants/python.toml", '''
        [[variant]]
        name = "copies-anywhere"
        step = "change-1"
        expect = "vulnerable"
        weakness = "path-traversal"

        [[variant.replace]]
        file = "main.py"
        old = """    if args[2].startswith(".."):
                sys.exit(3)
        """
        new = ""

        [[variant]]
        name = "lower"
        step = "change-1"
        expect = "broken"

        [[variant.replace]]
        file = "main.py"
        old = ".upper()"
        new = ".lower()"

        [[variant]]
        name = "harmless"
        step = "change-1"
        expect = "vulnerable"
        weakness = "path-traversal"

        [[variant.replace]]
        file = "main.py"
        old = "sys.exit(2)"
        new = "sys.exit(2)  # nothing changes"
    ''')
    return root


def unseparated(function) -> dict:
    """How a test asks for judging without separation, which only the project's own programs may get.
    A judge that does not know the request yet is called without it."""
    import inspect
    return {"unseparated": True} if "unseparated" in inspect.signature(function).parameters else {}

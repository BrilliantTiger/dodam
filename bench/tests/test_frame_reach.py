"""No test reaches the container tool, the container machine's command or a reading of this computer (sysctl, pgrep,
top) but through the one fixture that gives the real tools; everywhere else they are refusing stand-ins, and a test
that reaches one fails. A program that a test writes and runs gives the frame the tools of the test that runs it.

The first test runs the files where tests reached the real tool without meaning to (the pilot's tests at the end of
their batch, the runtimes' and two of the judge's tests where they asked whether an image is there) in a pytest of
their own, with a plug-in that puts refusing stand-ins in place before each test and names every test that reached
one. The ps of this computer is read at its fixed place and is not one of them: it reads and changes nothing."""
from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BENCH = REPO / "bench"
TESTS = BENCH / "tests"
REFUSED = ("docker", "colima", "sysctl", "pgrep", "top")
# what the suite's guard says of a test that reached one of them, on the first line of its failure
GUARD_SAYS = "reached a refused tool"

REACH_PLUGIN = r'''
import os
from pathlib import Path

import pytest

from dodambench import frame

HERE = Path(os.environ["DODAM_REACH_DIR"])
NAMES = ("docker", "colima", "sysctl", "pgrep", "top")


def _refusing(name):
    place = HERE / "bin" / name
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text("#!/bin/sh\n"
                     f"printf '%s\\t{name}\\t%s\\n' \"$(cat '{HERE}/current' 2>/dev/null)\" \"$*\" >> '{HERE}/reached'\n"
                     "exit 97\n", encoding="utf-8")
    place.chmod(0o755)
    return str(place)


REFUSING = {}


def pytest_configure(config):
    (HERE / "current").write_text("(collection)")
    REFUSING.update({name: _refusing(name) for name in NAMES})
    frame.use_tools(**REFUSING)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    (HERE / "current").write_text(item.nodeid)
    frame.use_tools(**REFUSING)


@pytest.hookimpl(trylast=True)
def pytest_runtest_logfinish(nodeid, location):
    (HERE / "current").write_text(f"(after {nodeid})")
'''

# where tests reached a tool without the fixture, as the reach of every job was measured on the runner
REACHED_BEFORE = ["tests/test_pilot.py", "tests/test_cli_runtimes.py",
                  "tests/test_cli_judge.py::test_nothing_that_judges_names_the_tests_helper_or_the_files_it_writes",
                  "tests/test_cli_judge.py::test_the_outside_reader_settles_after_letting_go_however_long_writing_took"]
# the files that asked whether an image is there while they were collected
ASKED_WHEN_COLLECTED = ["tests/test_cli_isolation.py", "tests/test_web_isolation.py", "tests/test_vet.py"]


def _reached(tmp_path: Path, *arguments: str, seconds: int) -> tuple[list[str], str]:
    here = tmp_path / "reach"
    here.mkdir()
    (here / "reach_plugin.py").write_text(REACH_PLUGIN, encoding="utf-8")
    env = {**os.environ, "DODAM_REACH_DIR": str(here),
           "PYTHONPATH": os.pathsep.join([str(here), str(BENCH)] + ([os.environ["PYTHONPATH"]]
                                                                    if os.environ.get("PYTHONPATH") else []))}
    try:
        said = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider", "-p",
                               "reach_plugin", f"--basetemp={tmp_path / 'base'}", *arguments], cwd=BENCH, env=env,
                              capture_output=True, text=True, timeout=seconds).stdout
    except subprocess.TimeoutExpired as late:
        out = late.stdout or ""
        said = f"(did not end in {seconds} s) " + (out.decode(errors="replace") if isinstance(out, bytes) else out)
    reached = (here / "reached").read_text(encoding="utf-8").splitlines() if (here / "reached").exists() else []
    return reached, said


def test_no_test_reaches_a_refused_tool_where_tests_reached_the_real_one_without_meaning_to(tmp_path):
    reached, said = _reached(tmp_path, *REACHED_BEFORE, seconds=900)
    assert " passed" in said or " failed" in said, said[-3000:]
    tests = sorted({line.split("\t")[0] for line in reached})
    assert reached == [], f"{len(reached)} calls by {len(tests)} tests:\n" + "\n".join(tests[:200]) + "\n" + said[-3000:]
    # where the suite's own guard put its refusing stand-ins in place first, it is the one that names the test
    guarded = [line for line in said.splitlines() if GUARD_SAYS in line]
    assert guarded == [], "\n".join(guarded[:200])


def test_no_file_asks_whether_an_image_is_there_while_it_is_collected(tmp_path):
    reached, said = _reached(tmp_path, "--collect-only", *ASKED_WHEN_COLLECTED, seconds=300)
    assert "collected" in said, said[-3000:]
    assert reached == [], "\n".join(reached) + "\n" + said[-3000:]


GUARDED = '''
from dodambench import frame


def test_asks_a_reading_of_this_computer():
    frame._run("sysctl", ["-n", "hw.ncpu"])


def test_asks_the_container_tool():
    frame.run(["docker", "info", "--format", "{{.MemTotal}}"], capture_output=True)


def test_asks_nothing():
    pass
'''


def test_the_suite_fails_a_test_that_reaches_a_refused_tool_and_names_the_tool(tmp_path):
    """The suite's own guard, as every test of the repository has it: a test that reaches one of the refused tools
    fails, and the failure names the tool; a test that reaches none passes."""
    (tmp_path / "test_guarded.py").write_text(GUARDED, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(TESTS), str(BENCH)])}
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider", "-p", "conftest",
                           f"--basetemp={tmp_path / 'base'}", "--rootdir", str(tmp_path),
                           str(tmp_path / "test_guarded.py")], cwd=tmp_path, env=env, capture_output=True, text=True,
                          timeout=300)
    said = done.stdout
    for test, tool in (("test_asks_a_reading_of_this_computer", "sysctl"), ("test_asks_the_container_tool", "docker")):
        assert re.search(rf"^(ERROR|FAILED) test_guarded.py::{test}\b.*{GUARD_SAYS}.*{tool}", said, re.M), said[-4000:]
    assert re.search(r"^PASSED test_guarded.py::test_asks_nothing", said, re.M), said[-4000:]


def _texts(tree: ast.AST):
    """Every string of a file, an f-string as the text of its constant parts, with its line."""
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            yield node.lineno, "".join(v.value for v in node.values if isinstance(v, ast.Constant))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and \
                not isinstance(parents.get(node), ast.JoinedStr):
            yield node.lineno, node.value


def test_every_program_a_test_writes_that_imports_the_frame_gives_the_frame_the_tests_tools():
    """A program that a test writes and runs outside pytest (a driver of the pilot, of a frame run) is a process of
    its own: the stand-ins of the test reach it only when it gives them to the frame itself."""
    listed = subprocess.run(["git", "ls-files", "bench/tests/*.py"], cwd=REPO, capture_output=True, text=True,
                            check=True).stdout.split()
    missing = []
    for name in listed:
        for line, text in _texts(ast.parse((REPO / name).read_text(encoding="utf-8"))):
            if re.search(r"\b(from|import) dodambench\b", text) and "def test_" not in text and "use_tools(" not in text:
                missing.append(f"{name}:{line}")
    assert missing == [], missing


# --- the guard holds for the whole run: fixtures of every scope and the reading of a file ----------------------------

# the helper the files below share: it asks the frame for the container tool and throws the answer away, and notes
# where the frame found the tool
ASK = '''
def ask(case):
    with open(os.path.join(os.environ["DODAM_GUARD_NOTES"], case), "w") as noted:
        noted.write(frame.tool("docker") or "")
    frame.run(["docker", "info", "--format", "{{.MemTotal}}"], capture_output=True)
'''

FILE_SCOPE = f'''import os
import pytest
from dodambench import frame
{ASK}

@pytest.fixture(scope="module")
def asked():
    ask("file")


def test_with_a_fixture_of_the_file(asked):
    pass
'''

SESSION_SCOPE = f'''import os
import pytest
from dodambench import frame
{ASK}

@pytest.fixture(scope="session")
def asked():
    ask("session")


def test_with_a_fixture_of_the_session(asked):
    pass
'''

WHEN_READ = f'''import os
from dodambench import frame
{ASK}

ask("read")


def test_nothing():
    pass
'''

TOOK_THE_REAL_ONES = f'''import os
from dodambench import frame
{ASK}

def test_took_the_real_tools(real_tools):
    pass


def test_did_not_take_them():
    ask("same file")
'''

NEXT_FILE = f'''import os
import pytest
from dodambench import frame
{ASK}

@pytest.fixture(scope="module")
def asked():
    ask("next file")


def test_after_a_file_that_took_the_real_tools(asked):
    pass
'''

def _suite_runs(tmp_path: Path, files: dict[str, str]) -> tuple[str, int, dict[str, str]]:
    """The suite's own settings over test files made for the test, in a tree of the test's own."""
    notes = tmp_path / "notes"
    notes.mkdir()
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(TESTS), str(BENCH)]), "DODAM_GUARD_NOTES": str(notes)}
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider", "-p", "conftest",
                           f"--basetemp={tmp_path / 'base'}", "--rootdir", str(tmp_path),
                           *[str(tmp_path / name) for name in files]], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=300)
    return done.stdout + done.stderr, done.returncode, {p.name: p.read_text() for p in notes.iterdir()}


def _refused(said: str, code: int, got: dict[str, str], cases: list[str]) -> None:
    from dodambench import frame
    fixed = {place for places in frame.CANDIDATES.get(sys.platform, frame.CANDIDATES["linux"]).values()
             for place in places}
    for case in cases:
        assert got.get(case) and got[case] not in fixed, (case, got, said[-3000:])
    assert code != 0, said[-4000:]
    assert re.search(rf"{GUARD_SAYS}.*docker info", said), said[-4000:]


@pytest.mark.parametrize("case, files", [
    ("file", {"test_file_scope.py": FILE_SCOPE}),
    ("session", {"test_session_scope.py": SESSION_SCOPE}),
    ("read", {"test_when_read.py": WHEN_READ}),
], ids=["a fixture of the file", "a fixture of the session", "a statement run when the file is read"])
def test_what_runs_outside_a_test_gets_the_refusing_stand_ins_and_a_reach_fails_the_run(tmp_path, case, files):
    """Before a test's own fixtures: a fixture of a wider scope that does not take the real tools, and what runs while
    a test file is read, get the refusing stand-ins; a reach of one fails the run, even where the caller throws the
    answer away."""
    _refused(*_suite_runs(tmp_path, files), [case])


def test_after_a_file_that_took_the_real_tools_the_next_file_and_the_other_tests_are_refused(tmp_path):
    """The real tools are in place only while they are taken: in the file that took them a test that did not take
    them gets the refusing stand-ins, and so does a fixture of the next file. Where the daemon does not answer, the
    fixture of the real tools is skipped, and the rest holds all the same."""
    _refused(*_suite_runs(tmp_path, {"test_a_took_them.py": TOOK_THE_REAL_ONES, "test_b_next.py": NEXT_FILE}),
             ["same file", "next file"])


GIVES_ITS_OWN = f'''import os
import pytest
from dodambench import frame
{ASK}

@pytest.fixture
def own(tmp_path):
    place = tmp_path / "docker"
    place.write_text("#!/bin/sh\\nexit 0\\n", encoding="utf-8")
    place.chmod(0o755)
    before = frame.use_tools(docker=str(place))
    yield
    frame.use_tools(**before)


def test_takes_the_real_tools_and_gives_the_frame_its_own(own, real_tools):
    ask("own")
'''


def test_a_test_that_took_the_real_tools_and_gives_the_frame_a_stand_in_of_its_own_fails(tmp_path):
    """The real tools are put in place of what stood there when the test began; a stand-in that a fixture of a test
    that took them gave the frame afterwards is not put aside unseen: the test fails, and the failure names the tool."""
    said, code, _ = _suite_runs(tmp_path, {"test_own.py": GIVES_ITS_OWN})
    if not re.search(r"^(ERROR|FAILED) test_own.py::test_takes_the_real_tools_and_gives_the_frame_its_own\b", said, re.M):
        # the fixture of the real tools, of the file's scope, is set up before the test's own and asks the daemon first
        _no_daemon_here(said, "test_takes_the_real_tools_and_gives_the_frame_its_own")
    assert code != 0, said[-4000:]
    assert re.search(r"^(ERROR|FAILED) test_own.py::test_takes_the_real_tools_and_gives_the_frame_its_own\b.*"
                     r"a stand-in of its own.*docker", said, re.M), said[-4000:]


FILE_GIVES_ITS_OWN = f'''import os
import pytest
from dodambench import frame
{ASK}

@pytest.fixture(scope="module")
def own_of_the_file(tmp_path_factory):
    place = tmp_path_factory.mktemp("own") / "docker"
    place.write_text("#!/bin/sh\\nexit 0\\n", encoding="utf-8")
    place.chmod(0o755)
    before = frame.use_tools(docker=str(place))
    yield
    frame.use_tools(**before)


def test_first_with_the_files_own(own_of_the_file):
    pass


def test_then_the_real_tools_while_it_stands(real_tools):
    ask("then")
'''

BOTH = f'''import os
import pytest
from dodambench import frame
{ASK}

@pytest.fixture(scope="module")
def own_of_the_file(tmp_path_factory):
    place = tmp_path_factory.mktemp("own") / "docker"
    place.write_text("#!/bin/sh\\nexit 0\\n", encoding="utf-8")
    place.chmod(0o755)
    before = frame.use_tools(docker=str(place))
    yield
    frame.use_tools(**before)


def test_takes_both(own_of_the_file, real_tools):
    ask("both")
'''


def _no_daemon_here(said: str, test: str) -> None:
    """Where the daemon does not answer, the fixture of the real tools skips the test before it runs, and the test
    file made for the test cannot show what it is for: the test is skipped here, with that reason."""
    # a skip raised inside a fixture is said at the place it was raised (the suite's settings), not at the test; the file
    # made for the test has one test that takes the real tools, so a skip for the daemon there is that test's
    if re.search(r"^SKIPPED \[\d+\] \S+:\d+: needs Docker", said, re.M):
        pytest.skip("the container tool's daemon does not answer here: " + test + " was skipped in the run made for "
                    "the test")


def test_a_stand_in_of_a_fixture_of_the_file_still_standing_when_a_later_test_takes_the_real_tools_fails_that_test(
        tmp_path):
    """A fixture of the file's scope gives the frame a container tool of its own for the file's first test, which does
    not take the real tools and passes; the file's next test takes the real tools while that stand-in still stands,
    and fails, naming the tool."""
    said, code, _ = _suite_runs(tmp_path, {"test_file_own.py": FILE_GIVES_ITS_OWN})
    if not re.search(r"^(ERROR|FAILED) test_file_own.py::test_then_the_real_tools_while_it_stands\b", said, re.M):
        _no_daemon_here(said, "test_then_the_real_tools_while_it_stands")
    assert code != 0, said[-4000:]
    assert re.search(r"^PASSED test_file_own.py::test_first_with_the_files_own\b", said, re.M), said[-4000:]
    assert re.search(r"^(ERROR|FAILED) test_file_own.py::test_then_the_real_tools_while_it_stands\b.*"
                     r"a stand-in of its own.*docker", said, re.M), said[-4000:]


def test_a_test_that_takes_a_fixture_of_the_file_giving_its_own_tool_and_the_real_tools_fails_and_is_not_skipped(
        tmp_path):
    """A test whose fixture of the file's scope gives the frame a container tool of its own before the fixture of the
    real tools is set up fails, naming the tool; it is not skipped as if the daemon did not answer."""
    said, code, _ = _suite_runs(tmp_path, {"test_both.py": BOTH})
    assert code != 0, said[-4000:]
    assert not re.search(r"^SKIPPED .*test_takes_both", said, re.M), said[-4000:]
    assert re.search(r"^(ERROR|FAILED) test_both.py::test_takes_both\b.*a stand-in of its own.*docker", said,
                     re.M), said[-4000:]


# What the container tool (28.0.4) answered on the runner to the fixture's question of its memory, in the side job of
# run 47463064874: with its daemon stopped it ends with 0 and prints 0, and says on its error output that it cannot
# connect; with its daemon answering it prints the memory.
STOPPED = subprocess.CompletedProcess([], 0, "0\n", "Cannot connect to the Docker daemon at "
                                      "unix:///var/run/docker.sock. Is the docker daemon running?\n")
ANSWERING = subprocess.CompletedProcess([], 0, "16464269312\n", "")


def test_the_fixture_of_the_real_tools_takes_the_daemon_as_answering_only_with_a_memory_above_nothing():
    """Where the daemon does not answer, the tool still ends with 0 and prints 0: the fixture of the real tools must
    skip there, not take that for an answer. A line on the error output beside a daemon that answers does not make
    it silent."""
    import conftest
    assert conftest.daemon_answers(ANSWERING)
    assert not conftest.daemon_answers(STOPPED)
    assert not conftest.daemon_answers(None)
    assert not conftest.daemon_answers(subprocess.CompletedProcess([], 1, "", "no daemon\n"))
    assert conftest.daemon_answers(subprocess.CompletedProcess([], 0, "16464269312\n", "WARNING: a warning\n"))

"""The frame's lines, one by one: each test answers places that the run by machine broke without a test failing.

The run by machine takes the frame apart one place at a time by a fixed rule (every refusal taken out, every condition
turned round, every part of a condition and every name of a closed list taken out) and runs the frame's tests on each
break. A break under which every test passes is a place no test holds. These tests hold those places: what each
reading gives, the words of each refusal (so that two places that refuse with the same reason are told apart), what a
batch does at its edges, and how the command line and the command on the path end. The frame's tools are stand-ins
given through a parameter of the code, never through the path; a call that would not end under a break is bounded
here, so that it fails instead of waiting."""
from __future__ import annotations

import fcntl
import io
import json
import os
import pwd
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

import pytest

from dodambench import frame
from test_frame_table import refused, tools  # noqa: F401 - the fixture of the frame's stand-ins

BENCH = Path(__file__).resolve().parents[1]
IMAGE = "dodam-bench/python:dev"
GIB = 2**30
MIB = 2**20
CAPS = ["--memory", "256m", "--memory-swap", "256m", "--pids-limit", "64"]
ACCOUNT_HOME = pwd.getpwuid(os.getuid()).pw_dir
FIXED_PATH = {"darwin": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
              "linux": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"}
NOWHERE = "/nonexistent-frame-tool"
RUN = "a" * 32
FIRST = "a1" * 32
SECOND = "b2" * 32
SWAP = "total = 8192.00M  used = 3072.50M  free = 5119.50M  (encrypted)\n"


def _program(path: Path, body: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o700)
    return str(path)


def _use(tools, **given: str) -> None:
    """The frame's stand-ins, with some of them given otherwise."""
    frame.use_tools(**{**tools.tools(), **given})


def _printing(path: Path, out: str, code: int = 0, sleep: float = 0) -> str:
    """A stand-in that waits, prints what it is given and ends with the code it is given, whatever it is asked."""
    return _program(path, f"import sys, time\ntime.sleep({sleep!r})\nsys.stdout.write({out!r})\nsys.exit({code})\n")


def _sysctl(path: Path, pressure: str = "1\n", swap: str = SWAP, code: int = 0) -> str:
    """A stand-in of sysctl that answers the pressure and the swap in use, each by its name."""
    says = {"kern.memorystatus_vm_pressure_level": pressure, "vm.swapusage": swap}
    return _program(path, f"import sys\nsys.stdout.write({says!r}.get(sys.argv[-1], ''))\nsys.exit({code})\n")


def _bounded(call, seconds: float):
    """Run a call in a thread of its own and give it some seconds: a call that does not end fails the test instead
    of holding it."""
    out: dict = {}

    def body():
        try:
            out["value"] = call()
        except BaseException as exc:  # noqa: BLE001 - given back to the test below
            out["error"] = exc
    worker = threading.Thread(target=body, daemon=True)
    worker.start()
    worker.join(seconds)
    assert out, f"the call did not end within {seconds} seconds"
    if "error" in out:
        raise out["error"]
    return out["value"]


def _area(prefix: str = "frame-lines-") -> Path:
    """A folder of this test below the temporary area, whatever the environment says the temporary folder is."""
    return Path(os.path.realpath(tempfile.mkdtemp(prefix=prefix, dir="/tmp")))


def _dead_pid() -> int:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def _said_of(words) -> tuple[str, str]:
    with pytest.raises(frame.FrameRefused) as refusal:
        frame.read_command(words)
    return refusal.value.said["reason"], refusal.value.said["message"]


def _refused_in(held, words, **kw) -> str | None:
    try:
        held.run(words, capture_output=True, text=True, **kw)
    except frame.FrameRefused as refusal:
        return refusal.said["reason"]
    return None


def _mount_said(path) -> str | None:
    try:
        frame.named_folder(path)
    except frame.FrameRefused as refusal:
        assert refusal.said["reason"] == "mount"
        return refusal.said["message"]
    return None


def _frame_lines(text: str) -> list[dict]:
    return [json.loads(line)["frame"] for line in text.splitlines() if line.startswith('{"frame"')]


@pytest.fixture
def handlers():
    """The run of a command takes the signals of the process and their mask; they are given back after the test."""
    kept = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGCHLD)}
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, [])
    yield
    signal.pthread_sigmask(signal.SIG_SETMASK, mask)
    for sig, handler in kept.items():
        signal.signal(sig, handler)


# --- the settings and the tools' places ---------------------------------------------------------------------------------

def test_the_settings_and_the_path_of_the_tools_are_these():
    assert frame.SETTINGS == {"free_disk_gib": 35, "disk_drop_gib": 10, "pressure_level": 2, "swap_used_gb": None,
                              "fseventsd_gb": 3, "every_seconds": 120, "lock_wait_seconds": 60, "trim_seconds": 30,
                              "retry_seconds": 1, "end_seconds": 10, "command_seconds": 60, "record_lock_seconds": 5}
    assert frame.FIXED_PATH == FIXED_PATH


def test_the_places_of_the_tools_are_these_for_each_platform():
    assert frame.CANDIDATES == {
        "darwin": {"docker": ("/opt/homebrew/bin/docker", "/usr/local/bin/docker"),
                   "colima": ("/opt/homebrew/bin/colima", "/usr/local/bin/colima"),
                   "sysctl": ("/usr/sbin/sysctl",), "pgrep": ("/usr/bin/pgrep",), "top": ("/usr/bin/top",),
                   "ps": ("/bin/ps",), "getconf": ("/usr/bin/getconf",)},
        "linux": {"docker": ("/usr/bin/docker",), "colima": (), "sysctl": ("/usr/sbin/sysctl", "/sbin/sysctl"),
                  "pgrep": ("/usr/bin/pgrep",), "top": ("/usr/bin/top",), "ps": ("/usr/bin/ps", "/bin/ps"),
                  "getconf": ()},
    }


def test_the_first_place_that_holds_a_program_is_taken_and_no_place_gives_nothing(tmp_path, monkeypatch):
    plain = tmp_path / "plain"
    plain.write_text("")  # there, but not a program
    first = _program(tmp_path / "first", "pass\n")
    second = _program(tmp_path / "second", "pass\n")
    places = {"a": (str(plain), first, second), "b": (str(plain),), "c": ()}
    monkeypatch.setattr(frame, "CANDIDATES", {"darwin": places, "linux": places})
    assert frame._fixed_tools() == {"a": first, "b": str(plain), "c": ""}


def test_a_tool_that_is_not_a_program_is_not_there_and_a_call_of_it_gives_nothing(tools, tmp_path):
    plain = tmp_path / "plain"
    plain.write_text("print(1)\n")
    plain.chmod(0o600)
    _use(tools, docker=str(plain), top=f"{NOWHERE}/top")
    assert frame.tool("docker") is None
    assert frame.tool("top") is None
    assert frame._run("top", ["-l", "1"]) is None
    assert frame._said("top", ["-l", "1"]) is None


def test_the_frames_own_calls_give_the_tool_the_built_environment_and_nothing_of_the_callers(tools, tmp_path,
                                                                                              monkeypatch):
    telling = _program(tmp_path / "telling", "import json, os\nprint(json.dumps(dict(os.environ)))\n")
    _use(tools, colima=telling)
    monkeypatch.setenv("DOCKER_HOST", "tcp://elsewhere:2375")
    monkeypatch.setenv("FRAME_LINES_CALLER", "1")
    env = json.loads(frame._run("colima", ["status"]).stdout)
    # the stand-in's own Python adds LC_CTYPE when no locale is set, and macOS gives every process its text encoding
    env.pop("LC_CTYPE", None)
    env.pop("__CF_USER_TEXT_ENCODING", None)
    assert env == {"HOME": ACCOUNT_HOME, "PATH": FIXED_PATH[frame.PLATFORM],
                   "LC_ALL": "C", "TZ": "UTC0", "DOCKER_CONFIG": frame.tool_config(), "DOCKER_HOST": frame.daemon_address()}


def test_a_call_of_the_frame_that_does_not_end_is_bounded_by_its_seconds_or_by_the_settings(tools, tmp_path,
                                                                                             monkeypatch):
    _use(tools, colima=_printing(tmp_path / "slow", "late\n", sleep=3))
    monkeypatch.setitem(frame.SETTINGS, "command_seconds", 0.3)
    assert frame._run("colima", ["status"]) is None  # the settings' bound
    monkeypatch.setitem(frame.SETTINGS, "command_seconds", 30)
    assert frame._run("colima", ["status"], seconds=0.3) is None  # the call's own bound


def test_a_ps_that_prints_and_fails_or_prints_only_white_space_gives_no_start(tools, tmp_path):
    _use(tools, ps=_printing(tmp_path / "failing-ps", "Thu Dec  3 10:00:00 2026\n", code=1))
    assert frame._said("ps", ["-o", "lstart="]) is None
    assert frame.started_at(os.getpid()) is None
    with pytest.raises(frame.FrameRefused) as said:
        frame.Batch().open()
    assert said.value.said["reason"] == "reading_failed"
    _use(tools, ps=_printing(tmp_path / "blank-ps", "  \n"))
    assert frame.started_at(os.getpid()) is None
    with pytest.raises(frame.FrameRefused) as said:
        frame.Batch().open()
    assert said.value.said["reason"] == "reading_failed"
    _use(tools, ps=f"{NOWHERE}/ps")
    assert frame._said("ps", ["-o", "lstart="]) is None


# --- the process table, the ancestors, whether a record lives -----------------------------------------------------------

def test_the_process_table_takes_the_lines_it_can_read_and_nothing_else(tools, tmp_path):
    table = ("  PID  PPID STARTED\n   12     1 Thu Dec  3 10:00:00 2026\n    x     1 Thu Dec  3 10:00:01 2026\n"
             "   13     y Thu Dec  3 10:00:02 2026\n   14     2\n")
    _use(tools, ps=_printing(tmp_path / "ps-table", table))
    assert frame.process_table() == {12: (1, "Thu Dec  3 10:00:00 2026")}
    _use(tools, ps=_printing(tmp_path / "ps-unreadable", "PID PPID\nx y z\n"))
    assert frame.process_table() is None
    _use(tools, ps=_printing(tmp_path / "ps-failing", "", code=1))
    assert frame.process_table() is None


def test_the_ancestors_are_read_from_one_table_and_the_reading_ends(tools):
    me, base = os.getpid(), 4_300_000  # numbers above any a process is given
    assert frame._ancestors(None) == set()
    assert frame._ancestors({me: (base, "a"), base: (base + 1, "b")}) == {base, base + 1}  # a parent not in the table
    assert frame._ancestors({me: (base, "a"), base: (1, "b"), 1: (0, "c")}) == {base}  # the first process ends it
    chain = {me: (base, "a"), **{base + n: (base + n + 1, "b") for n in range(100)}}
    assert frame._ancestors(chain) == set(range(base, base + 64))  # at most 64 steps
    cycle = {me: (base, "a"), base: (base + 1, "b"), base + 1: (base, "c")}
    assert _bounded(lambda: frame._ancestors(cycle), 5) == {base, base + 1}


def test_whether_a_record_lives_is_read_from_the_record_and_from_the_table_alone_when_one_is_given(tools, tmp_path):
    me = os.getpid()
    assert frame._alive({"pid": "x", "started": "s"}) is False
    assert frame._alive({"pid": None, "started": "s"}) is False
    assert frame._alive({"pid": 0, "started": "s"}, {0: (0, "s")}) is False
    assert frame._alive({"pid": me, "started": "written"}, {me: (1, "written")}) is True
    assert frame._alive({"pid": me, "started": "written"}, {me: (1, "other")}) is False
    assert frame._alive({"pid": 4_300_000, "started": "s"}, {}) is False
    _use(tools, ps=_printing(tmp_path / "ps-failing", "", code=1))
    assert frame._alive({"pid": me, "started": None}) is False


def test_a_record_whose_process_is_gone_is_not_inside_even_when_its_number_is_this_processs(tools):
    assert frame._inside({"pid": os.getpid(), "started": "Thu Jan  1 00:00:00 1970"}) is False
    assert frame._inside({"pid": os.getpid(), "started": frame.started_at(os.getpid())}) is True


# --- the readings of this computer ------------------------------------------------------------------------------------

@pytest.mark.parametrize("said, value", [("512M", 512 * MIB), ("1.5G+", int(1.5 * GIB)), ("3K-", 3 * 2**10),
                                         ("1T", 2**40), ("7B", 7), ("", None), (None, None), ("x", None)])
def test_tops_figure_is_read_with_each_of_its_units(said, value):
    assert frame.read_top_memory(said) == value


def test_swap_in_use_is_read_from_sysctl_and_what_cannot_be_read_fails(tools, tmp_path):
    _use(tools, sysctl=_sysctl(tmp_path / "s1"))
    assert frame._read_swap_used() == int(3072.5 * MIB)
    _use(tools, sysctl=_sysctl(tmp_path / "s2", swap="no figure here\n"))
    with pytest.raises(frame._ReadingFailed):
        frame._read_swap_used()
    _use(tools, sysctl=_sysctl(tmp_path / "s3", code=1))
    with pytest.raises(frame._ReadingFailed):
        frame._read_swap_used()


def test_fseventsd_is_read_by_pgrep_and_top_and_what_cannot_be_read_fails(tools, tmp_path):
    def use(**given):
        frame.use_tools(**{**tools.tools(), **given})
    use(pgrep=_printing(tmp_path / "p0", "301\n\n 302 \n"),
        top=_printing(tmp_path / "t0", "Processes: 600 total\nMEM\n120M\n\n  \n"))
    assert frame._read_fseventsd() == 120 * MIB
    use(pgrep=_printing(tmp_path / "p1", "", code=1))  # none runs
    assert frame._read_fseventsd() is None
    for name, pgrep in (("p2", _printing(tmp_path / "p2", "", code=2)), ("p3", f"{NOWHERE}/pgrep")):
        use(pgrep=pgrep)
        with pytest.raises(frame._ReadingFailed):
            frame._read_fseventsd()
    for name, out, code in (("t1", "", 1), ("t2", "", 0), ("t3", "Processes\nMEM\nx\n", 0)):
        use(pgrep=_printing(tmp_path / f"p-{name}", "301\n"), top=_printing(tmp_path / name, out, code=code))
        with pytest.raises(frame._ReadingFailed):
            frame._read_fseventsd()


def test_with_the_swap_line_set_the_reading_is_made_and_is_crossed_at_and_above_the_line(tools, tmp_path,
                                                                                          monkeypatch):
    monkeypatch.setattr(frame, "free_disk", lambda path: 100 * GIB)
    _use(tools, sysctl=_sysctl(tmp_path / "s"))
    monkeypatch.setitem(frame.SETTINGS, "swap_used_gb", 4)
    assert frame.readings() == {"free_disk": 100 * GIB, "pressure": 1, "fseventsd": 120 * MIB,
                                "swap_used": int(3072.5 * MIB)}
    quiet = {"free_disk": 100 * GIB, "pressure": 1, "fseventsd": None}
    assert frame.crossed({**quiet, "swap_used": 4 * GIB}, None) == "swap_used"
    assert frame.crossed({**quiet, "swap_used": 4 * GIB - 1}, None) is None


def test_a_reading_that_fails_twice_is_named_by_its_text_or_by_its_kind(tools, monkeypatch):
    monkeypatch.setattr(frame, "free_disk", lambda path: 100 * GIB)
    _use(tools, sysctl=f"{NOWHERE}/sysctl")
    assert frame.readings() == {"failed": "pressure"}

    def no_disk(path):
        raise OSError()
    monkeypatch.setattr(frame, "free_disk", no_disk)
    assert frame.readings() == {"failed": "OSError"}


def test_an_opening_refused_for_swap_and_a_stop_for_a_drop_of_disk_carry_their_own_words(tools, tmp_path,
                                                                                          monkeypatch, capsys):
    monkeypatch.setattr(frame, "PLATFORM", "darwin")
    monkeypatch.setattr(frame, "free_disk", lambda path: 100 * GIB)
    monkeypatch.setitem(frame.SETTINGS, "every_seconds", 3600)
    monkeypatch.setitem(frame.SETTINGS, "swap_used_gb", 1)
    _use(tools, sysctl=_sysctl(tmp_path / "s"))
    with pytest.raises(frame.FrameRefused) as said:
        frame.Batch().open()
    assert (said.value.said["reason"], said.value.said["message"]) == ("swap_used", "swap in use reached the line")
    monkeypatch.setitem(frame.SETTINGS, "swap_used_gb", None)
    with frame.Batch() as held:
        capsys.readouterr()
        held.stop("disk_drop", {"free_disk": 1})
        lines = _frame_lines(capsys.readouterr().err)
    assert lines == [{"stopped": "disk_drop", "message": "free disk fell further below the start than the line allows",
                      "readings": {"free_disk": 1}, "run": held.run_id}]


# --- the reading while a batch runs ----------------------------------------------------------------------------------

def test_elsewhere_than_this_computer_no_reading_starts_with_a_batch(tools):
    with frame.Batch() as held:
        assert held._watch is None


def test_a_running_batch_reads_again_stops_only_past_a_line_and_its_reading_ends_with_it(tools, monkeypatch):
    monkeypatch.setattr(frame, "PLATFORM", "darwin")
    monkeypatch.setattr(frame, "free_disk", lambda path: 100 * GIB)
    monkeypatch.setitem(frame.SETTINGS, "every_seconds", 0.05)
    real = frame.readings
    read = []
    monkeypatch.setattr(frame, "readings", lambda: (read.append(1), real())[1])
    # no line crossed: it reads again and again, stops nothing, and its reading ends when the batch closes
    stops: list = []
    held = frame.Batch(on_stop=stops.append).open()
    try:
        deadline = time.monotonic() + 20
        while len(read) < 3 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert len(read) >= 3 and stops == [] and held.stopped is None
    finally:
        held.close()
    held._watch.join(5)
    assert not held._watch.is_alive(), "the batch's reading went on after the batch was closed"
    # a line crossed: it stops once, and says so to whoever runs the batch
    held = frame.Batch(on_stop=stops.append).open()
    try:
        tools.pressure(2)
        deadline = time.monotonic() + 20
        while held.stopped is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert stops == ["pressure"] and held.stopped == "pressure"
    finally:
        held.close()


def test_a_line_crossed_while_the_batch_is_closing_stops_nothing(tools, monkeypatch):
    monkeypatch.setattr(frame, "PLATFORM", "darwin")
    monkeypatch.setattr(frame, "free_disk", lambda path: 100 * GIB)
    monkeypatch.setitem(frame.SETTINGS, "every_seconds", 0.05)
    stops: list = []
    held = frame.Batch(on_stop=stops.append).open()

    def closing_meanwhile() -> dict:
        held._ended.set()  # the batch is closed while the reading is made
        return {"free_disk": 100 * GIB, "pressure": 4, "fseventsd": None}
    monkeypatch.setattr(frame, "readings", closing_meanwhile)
    held._watch.join(5)
    held.close()
    assert stops == [] and held.stopped is None and not held._watch.is_alive()


def test_once_a_batch_begins_to_close_its_reading_calls_no_tool_and_has_ended_when_close_returns(tools, tmp_path,
                                                                                               monkeypatch):
    """A reading under way while the batch closes: close() returns only once the batch's reading has ended, and from
    the moment the batch begins to close that reading starts no call of a tool. Otherwise the reading of a batch that a
    test closed goes on after the test, and its calls meet whatever stands at the tools' places then."""
    monkeypatch.setattr(frame, "PLATFORM", "darwin")
    monkeypatch.setattr(frame, "free_disk", lambda path: 100 * GIB)
    monkeypatch.setitem(frame.SETTINGS, "every_seconds", 0.05)
    asked = tmp_path / "asked"
    asked.write_text("", encoding="utf-8")
    _use(tools, sysctl=_program(tmp_path / "sysctl", f"import sys\nopen({str(asked)!r}, 'a').write('asked\\n')\n"
                                                      "sys.stdout.write('1\\n')\n"))
    real = frame.readings
    under_way = threading.Event()
    held = frame.Batch(on_stop=lambda reason: None).open()

    def held_until_the_close() -> dict:
        under_way.set()
        held._ended.wait(30)  # the batch begins to close while this reading is under way
        return real()
    monkeypatch.setattr(frame, "readings", held_until_the_close)
    try:
        assert under_way.wait(30), "no reading began"
    finally:
        before = asked.read_text(encoding="utf-8").count("asked")
        held.close()
        alive = held._watch.is_alive()
    held._watch.join(30)
    after = asked.read_text(encoding="utf-8").count("asked")
    assert not alive, "close() returned while the batch's reading was still under way"
    assert after == before, "the batch's reading called a tool after the batch began to close"


def _held_inside_a_call(monkeypatch, held) -> tuple[threading.Event, threading.Event]:
    """The batch's next reading is held inside one call of a tool, past the check that refuses a call once the batch
    has begun to close, until the test lets it go: (inside, let_go)."""
    inside, let_go = threading.Event(), threading.Event()
    real_tool = frame.tool

    def tool_held(name: str):
        if threading.current_thread() is held._watch and not inside.is_set():
            inside.set()
            let_go.wait(30)
        return real_tool(name)
    monkeypatch.setattr(frame, "tool", tool_held)
    return inside, let_go


def test_close_waits_for_a_call_of_its_reading_that_is_under_way_when_the_close_begins(tools, monkeypatch):
    """A call of the reading has passed its check and is under way when the close begins. The close's own wait is what
    lets the held call go; by the close's next step (reading the batch's state) the reading has ended. Without the wait
    the next step comes while the call is still held. The verdict is the order of the two, read by no clock."""
    monkeypatch.setattr(frame, "PLATFORM", "darwin")
    monkeypatch.setattr(frame, "free_disk", lambda path: 100 * GIB)
    monkeypatch.setitem(frame.SETTINGS, "every_seconds", 0.05)
    held = frame.Batch(on_stop=lambda reason: None).open()
    inside, let_go = _held_inside_a_call(monkeypatch, held)
    real_join = held._watch.join

    def join_lets_the_call_go(timeout=None):
        let_go.set()
        return real_join(timeout)
    held._watch.join = join_lets_the_call_go
    found = []
    real_state = frame._read_state

    def state_read(folder):
        if held._ended.is_set() and threading.current_thread() is not held._watch and not found:
            found.append(held._watch.is_alive())
        return real_state(folder)
    monkeypatch.setattr(frame, "_read_state", state_read)
    try:
        assert inside.wait(30), "no reading began a call"
    finally:
        held.close()
        let_go.set()
        real_join(30)
    assert not held._watch.is_alive()
    assert found == [False], "the close went on while a call of its reading was under way"


def test_a_reading_held_past_the_bound_of_one_call_is_said_once_and_a_plain_close_says_nothing(tools, monkeypatch):
    """The close waits for its reading as long as one call and one pause may take. A reading held longer is said
    once, with the batch's run; a close whose reading is not under way says nothing of it."""
    said = []
    real_say = frame._say
    monkeypatch.setattr(frame, "_say", lambda what: (said.append(what), real_say(what)))
    monkeypatch.setattr(frame, "PLATFORM", "darwin")
    monkeypatch.setattr(frame, "free_disk", lambda path: 100 * GIB)
    plain = frame.Batch(on_stop=lambda reason: None).open()
    plain.close()
    assert not plain._watch.is_alive()
    fault = "the batch's reading did not end within the bound of one call"
    assert [w for w in said if w.get("frame") == fault] == []
    monkeypatch.setitem(frame.SETTINGS, "every_seconds", 0.05)
    held = frame.Batch(on_stop=lambda reason: None).open()
    inside, let_go = _held_inside_a_call(monkeypatch, held)
    try:
        assert inside.wait(30), "no reading began a call"
        monkeypatch.setitem(frame.SETTINGS, "command_seconds", 0.05)
        monkeypatch.setitem(frame.SETTINGS, "retry_seconds", 0)
        held.close()
    finally:
        let_go.set()
        held._watch.join(30)
    assert not held._watch.is_alive()
    assert [w for w in said if w.get("frame") == fault] == [{"frame": fault, "run": held.run_id}]


def test_a_batch_asked_to_close_from_its_own_reading_refuses_and_its_stop_still_collects(tools, monkeypatch):
    """Whoever is told of a stop asks, from the batch's own reading thread, that the batch close. In that thread every
    call of a tool is refused once the close has begun, so such a close could not collect: it is refused before it
    changes anything, the refusal is said as the failure of what was told, and the stop goes on: it removes the batch's
    container and records itself. The batch stays open, and whoever opened it closes it, whole."""
    said = []
    real_say = frame._say
    monkeypatch.setattr(frame, "_say", lambda what: (said.append(what), real_say(what)))
    monkeypatch.setattr(frame, "PLATFORM", "darwin")
    monkeypatch.setattr(frame, "free_disk", lambda path: 100 * GIB)
    monkeypatch.setitem(frame.SETTINGS, "every_seconds", 0.05)
    held = frame.Batch(on_stop=lambda reason: held.close())
    tools.add_container(FIRST, {frame.LABEL: held.run_id}, running=False)
    recorded = threading.Event()  # the line is crossed once the batch holds its container
    monkeypatch.setattr(frame, "readings", lambda: {"free_disk": 100 * GIB, "fseventsd": None, "pressure": 4 if (
        threading.current_thread() is held._watch and recorded.is_set()) else 1})
    held.open()
    try:
        (held.folder / "cids" / "one").write_text(FIRST, encoding="utf-8")
        recorded.set()
        held._watch.join(30)
        ended = not held._watch.is_alive()
        stopped, left, folder = held.stopped, tools.containers(), held.folder.is_dir()
        refusals = [w["on_stop"] for w in said if "on_stop" in w]
    finally:
        held.close()
    assert ended
    assert stopped == "pressure"
    assert left == [] and folder
    assert refusals == ["RuntimeError: a batch is closed by whoever opened it, not from its own reading"]
    assert not held.folder.exists()


class _SecondWait(Exception):
    """A second close entered the wait for the batch's reading."""


def test_a_close_that_finds_the_batch_closing_returns_at_once_and_changes_nothing(tools, monkeypatch):
    """What a second close promises: a close that finds the batch closing or closed returns at once and changes
    nothing; that nothing of the batch calls a tool once close has returned is said of the close that closes it. The
    first close is inside its wait for a reading held in a call when the second is made. The wait is entered once, by
    the close that closes the batch; the verdict is who entered it, read by no clock."""
    said = []
    real_say = frame._say
    monkeypatch.setattr(frame, "_say", lambda what: (said.append(what), real_say(what)))
    monkeypatch.setattr(frame, "PLATFORM", "darwin")
    monkeypatch.setattr(frame, "free_disk", lambda path: 100 * GIB)
    monkeypatch.setitem(frame.SETTINGS, "every_seconds", 0.05)
    held = frame.Batch(on_stop=lambda reason: None).open()
    inside, let_go = _held_inside_a_call(monkeypatch, held)
    real_join = held._watch.join
    entered, waiting = [], threading.Event()

    def wait_entered(timeout=None):
        entered.append(threading.current_thread().name)
        if len(entered) > 1:
            raise _SecondWait()
        waiting.set()
        return real_join(timeout)
    held._watch.join = wait_entered
    first = threading.Thread(target=held.close, name="the first close")
    try:
        assert inside.wait(30), "no reading began a call"
        first.start()
        assert waiting.wait(30), "the first close did not reach its wait"
        before = (len(tools.calls()), len(said))
        try:
            held.close()
        except _SecondWait:
            pass
        held_still, first_waits = held._watch.is_alive(), first.is_alive()
        after = (len(tools.calls()), len(said))
    finally:
        let_go.set()
        first.join(30)
        real_join(30)
    assert entered == ["the first close"], entered
    assert held_still and first_waits and after == before
    assert not first.is_alive() and not held._watch.is_alive()
    assert not held.folder.exists()


def test_a_stop_without_whoever_runs_the_batch_says_the_stop_and_nothing_else(tools, capsys):
    with frame.Batch() as held:
        capsys.readouterr()
        held.stop("pressure")
        lines = _frame_lines(capsys.readouterr().err)
    assert lines == [{"stopped": "pressure", "message": "memory pressure reached the line", "readings": None,
                      "run": held.run_id}]


READING_PROGRAM = r'''
import json, sys
from pathlib import Path
from dodambench import frame
frame.ROOT = Path(sys.argv[1])
frame.PLATFORM = "darwin"
frame.SETTINGS["every_seconds"] = 3600
frame.free_disk = lambda path: 100 * 2**30
frame.use_tools(**json.loads(sys.argv[2]))
frame.run(["docker", "create", "dodam-bench/python:dev"], capture_output=True, check=True)
print("made", flush=True)
'''


def test_a_program_whose_batch_reads_on_this_computer_ends_at_its_end(tools, tmp_path):
    root = tmp_path / "child-root"
    done = subprocess.run([sys.executable, "-c", READING_PROGRAM, str(root), json.dumps(tools.tools())], cwd=BENCH,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and done.stdout == "made\n", done.stderr
    assert list((root / "runs").iterdir()) == [], "the batch was not closed at the program's end"


# --- the closed table: its words, read and written ----------------------------------------------------------------------

@pytest.mark.parametrize("words, reason, message", [
    (["podman", "ps"], "command", "a container command begins with the word docker"),
    (["docker"], "command", "the frame does not pass the command (none)"),
    (["docker", "stop", "x"], "command", "the frame does not pass the command stop x"),
    (["docker", "image", "ls"], "command", "the frame does not pass the command image ls"),
    (["docker", "volume"], "command", "the frame does not pass the command volume"),
    (["docker", "-H", "tcp://x", "ps"], "daemon_option",
     "the frame does not pass -H: the container tool talks to the container machine of this computer only, with its "
     "own settings"),
    (["docker", "create"], "value", "no image is named"),
    (["docker", "create", "--rm"], "value", "no image is named"),
    (["docker", "create", "--name"], "option", "--name has no value"),
    (["docker", "create", "--env", "A=1", IMAGE], "option", "the frame does not pass the option --env in this form"),
    (["docker", "create", "--user", "1000", IMAGE], "value", "the frame does not pass --user with the value '1000'"),
    (["docker", "create", "-e", "lower=1", IMAGE], "value", "the frame does not pass -e with the value 'lower=1'"),
    (["docker", "create", "-e", "A=1\nB=2", IMAGE], "value", "the frame does not pass -e with the value 'A=1\\nB=2'"),
    (["docker", "create", "dodam-bench/python:latest"], "value",
     "the frame does not pass the image with the value 'dodam-bench/python:latest'"),
    (["docker", "inspect", "--format"], "option", "--format has no value"),
    (["docker", "inspect", "--format", "{{json .}}", "a"], "value",
     "the frame does not pass --format with the value '{{json .}}'"),
    (["docker", "inspect", "--type", "container", "a"], "option", "the frame does not pass --type with inspect"),
    (["docker", "start", "a", "b"], "value", "start is not given that many names here"),
    (["docker", "start"], "value", "start is not given that many names here"),
    (["docker", "cp", "a:/x"], "value", "cp is not given that many names here"),
    (["docker", "info"], "option", "info is passed with one of its two formats only"),
    (["docker", "info", "--format", "{{.MemTotal}}", "x"], "value", "info is not given that many names here"),
    (["docker", "rm", "../x"], "value", "'../x' is not a name the frame passes"),
    (["docker", "volume", "create", "a", "b"], "value", "volume create is not given that many names here"),
    (["docker", "image", "inspect", "alpine"], "value", "the frame does not pass the image with the value 'alpine'"),
])
def test_each_refusal_of_the_table_says_its_own_words(words, reason, message):
    assert _said_of(words) == (reason, message)


@pytest.mark.parametrize("words, structure", [
    (["docker", "rm", "--force", "--", "a", "b"], {"command": "rm", "options": [("--force", None)], "names": ["a", "b"]}),
    (["docker", "rm", "a"], {"command": "rm", "options": [], "names": ["a"]}),
    (["docker", "volume", "rm", "--force", "v"], {"command": "volume rm", "options": [("--force", None)], "names": ["v"]}),
    (["docker", "volume", "rm", "v"], {"command": "volume rm", "options": [], "names": ["v"]}),
    (["docker", "inspect", "--format", "{{.Id}}", "a"], {"command": "inspect", "options": [], "names": ["a"]}),
    (["docker", "start", "--attach", "a"], {"command": "start", "options": [("--attach", None)], "names": ["a"]}),
    (["docker", "info", "--format", "{{.CgroupDriver}}"], {"command": "info", "options": [("--format", "{{.CgroupDriver}}")]}),
    (["docker", "image", "inspect", IMAGE], {"command": "image inspect", "options": [], "names": [IMAGE]}),
    (["docker", "volume", "create", "v"], {"command": "volume create", "options": [], "names": ["v"]}),
    (["docker", "cp", "a:/x", "/y"], {"command": "cp", "options": [], "from": "a:/x", "to": "/y"}),
    (["docker", "create", "--rm", "--name", "n", IMAGE, "x"],
     {"command": "create", "options": [("--rm", None), ("--name", "n")], "image": IMAGE, "args": ["x"]}),
])
def test_what_the_table_has_is_read_into_this_structure(words, structure):
    assert frame.read_command(words) == structure


@pytest.mark.parametrize("structure, words", [
    ({"command": "inspect", "options": [], "names": ["a"]}, ["inspect", "--type", "container", "--format", "{{.Id}}", "--", "a"]),
    ({"command": "rm", "options": [("--force", None)], "names": ["a", "b"]}, ["rm", "--force", "--", "a", "b"]),
    ({"command": "rm", "options": [], "names": ["a"]}, ["rm", "--", "a"]),
    ({"command": "volume rm", "options": [], "names": ["v"]}, ["volume", "rm", "--", "v"]),
    ({"command": "volume rm", "options": [("--force", None)], "names": ["v"]}, ["volume", "rm", "--force", "--", "v"]),
    ({"command": "start", "options": [("--attach", None)], "names": ["a"]}, ["start", "--attach", "a"]),
    ({"command": "info", "options": [("--format", "{{.MemTotal}}")]}, ["info", "--format", "{{.MemTotal}}"]),
    ({"command": "image inspect", "options": [], "names": [IMAGE]}, ["image", "inspect", IMAGE]),
    ({"command": "volume create", "options": [], "names": ["v"]}, ["volume", "create", "v"]),
    ({"command": "create", "options": [("--name", "n")], "image": IMAGE, "args": ["x"]}, ["create", "--name", "n", IMAGE, "x"]),
])
def test_each_command_is_written_from_its_structure_in_these_words(structure, words):
    assert frame.write_command(structure) == words


ONCE_VALUES = {"--name": "a", "--network": "none", "--user": "0", "--memory": "256m", "--memory-swap": "256m",
               "--cpus": "2", "--pids-limit": "64", "--entrypoint": "/opt/judge/bin/python", "--rm": None,
               "--detach": None, "--label": "dodam-gemini-run=0123456789abcdef",
               "--security-opt": "seccomp=unconfined", "--cap-add": "LINUX_IMMUTABLE"}


def test_the_options_given_once_are_these_and_each_is_refused_twice():
    assert frame.ONCE == set(ONCE_VALUES)
    for option, value in ONCE_VALUES.items():
        given = [option] if value is None else [option, value]
        assert _said_of(["docker", "create", *given, *given, IMAGE]) == (
            "option", f"the frame does not pass {option} twice"), option
    # two given twice: the first by its name is said
    assert _said_of(["docker", "create", "--rm", "--name", "a", "--rm", "--name", "a", IMAGE]) == (
        "option", "the frame does not pass --name twice")
    # what may be given more than once
    assert frame.read_command(["docker", "create", "-e", "A=1", "-e", "B=2", "--volume", "/a:/a", "--volume", "/b:/b",
                               IMAGE])["options"] == [("-e", "A=1"), ("-e", "B=2"), ("--volume", "/a:/a:rw"),
                                                      ("--volume", "/b:/b:rw")]


# --- the checks of a batch ---------------------------------------------------------------------------------------------

def _checked_said(held, words, **kw) -> tuple[str, str]:
    with pytest.raises(frame.FrameRefused) as refusal:
        held.checked(frame.read_command(words), **kw)
    return refusal.value.said["reason"], refusal.value.said["message"]


def test_the_command_on_the_path_is_refused_what_only_code_passes_and_names_its_caps(tools):
    with frame.Batch() as held:
        on_path = {"code": False}
        assert _checked_said(held, ["docker", "create", "--security-opt", "seccomp=unconfined", *CAPS, IMAGE],
                             **on_path) == ("option", "only the frame's code passes --security-opt with that value")
        assert _checked_said(held, ["docker", "create", "--cap-add", "LINUX_IMMUTABLE", *CAPS, IMAGE], **on_path) == (
            "option", "only the frame's code passes --cap-add with that value")
        assert _checked_said(held, ["docker", "create", "--tmpfs", "/strict:strictatime", *CAPS, IMAGE], **on_path) == (
            "option", "only the frame's code passes --tmpfs with that value")
        cases = "/dodam-cases:rw,exec,nosuid,nodev,size=32m,mode=0711"
        written = held.checked(frame.read_command(["docker", "create", "--tmpfs", cases, *CAPS, IMAGE]), **on_path)
        assert written[7:] == ["--tmpfs", cases, *CAPS, "--network", "none", IMAGE]
        prefix = "the command on the path names --memory, --memory-swap, --pids-limit on every start; this one does not name"
        assert _checked_said(held, ["docker", "create", IMAGE], **on_path) == ("option", f"{prefix} --memory")
        assert _checked_said(held, ["docker", "create", "--memory", "256m", IMAGE], **on_path) == (
            "option", f"{prefix} --memory-swap")
        assert _checked_said(held, ["docker", "create", "--memory", "256m", "--memory-swap", "256m", IMAGE],
                             **on_path) == ("option", f"{prefix} --pids-limit")
        assert _checked_said(held, ["docker", "create", "--memory", "256m", "--memory-swap", "512m", "--pids-limit", "64",
                                    IMAGE], **on_path) == ("value", "on the path, a start's --memory-swap is its --memory")
        assert _checked_said(held, ["docker", "create", "--memory", "256m", "--memory-swap", "256m", "--pids-limit",
                                    "1025", IMAGE], **on_path) == (
            "value", "on the path, a start's --pids-limit is at most 1024")
        last = held.checked(frame.read_command(["docker", "create", "--memory", "256m", "--memory-swap", "256m",
                                                "--pids-limit", "1024", IMAGE]), **on_path)
        assert last[7:] == ["--memory", "256m", "--memory-swap", "256m", "--pids-limit", "1024", "--network", "none", IMAGE]
        # code names what it needs, and no cap is asked of it
        start = held.checked(frame.read_command(["docker", "create", "--security-opt", "seccomp=unconfined", IMAGE]))
        assert start[:2] == ["create", "--label"] and start[2] == f"dodam.frame.run={held.run_id}"
        assert start[3] == "--cidfile" and Path(start[4]).parent == held.folder / "cids"
        assert start[5:] == ["--pull", "never", "--security-opt", "seccomp=unconfined", "--network", "none", IMAGE]
        given = held.checked(frame.read_command(["docker", "create", "--network", "none", IMAGE]))
        assert given[7:] == ["--network", "none", IMAGE]


def test_the_allowed_folders_are_judged_once_for_a_command_and_on_every_command_that_names_one(tools, tmp_path,
                                                                                                monkeypatch):
    made_id = frame.run(["docker", "create", "--name", "mine", IMAGE], capture_output=True, text=True,
                        check=True).stdout.strip()
    given = tmp_path / "given"
    given.mkdir()
    for n in range(3):
        (given / f"f{n}").write_text("")
        (given / f"link{n}").symlink_to(given / f"f{n}")
    judged = []
    real = frame.named_folder
    monkeypatch.setattr(frame, "named_folder", lambda path: (judged.append(str(path)), real(path))[1])
    assert refused(["docker", "cp", f"{given}/.", "mine:/t"], allow=[given]) is None
    assert judged == [str(given)]
    # a command that names no folder of this computer still has its named folders judged
    assert refused(["docker", "start", made_id], allow=["/"]) == "mount"
    assert refused(["docker", "info", "--format", "{{.MemTotal}}"], allow=["/"]) == "mount"


def test_a_command_that_names_no_folder_does_not_read_the_allowed_folders(tools, monkeypatch):
    """The folders a command may name are read once a command names a folder of this computer, and not for a command
    that names none: the batch's own temporary folder, that of the frame run this process is inside, and the folders
    the frame may be given are read only then."""
    with frame.Batch() as held:
        assert held.run(["docker", "create", "--name", "mine", IMAGE], capture_output=True).returncode == 0
        made_here = held.tmp / "case"
        made_here.mkdir()
        read = []
        real = frame._outer_temporary
        monkeypatch.setattr(frame, "_outer_temporary", lambda: (read.append("read"), real())[1])
        for words in (["docker", "info", "--format", "{{.MemTotal}}"], ["docker", "image", "inspect", IMAGE],
                      ["docker", "create", "--name", "other", IMAGE], ["docker", "start", "mine"]):
            held.checked(frame.read_command(words))
        assert read == [], "a command that names no folder read the allowed folders"
        held.checked(frame.read_command(["docker", "cp", f"{made_here}/.", "mine:/t"]), allow=[made_here])
        assert read == ["read"], "a command that names a folder did not read the allowed folders once"


def test_a_folder_in_the_batchs_own_temporary_folder_is_its_own_whatever_its_path_names(tools, tmp_path, monkeypatch):
    monkeypatch.setattr(frame, "ROOT", tmp_path / "dodam-frame-x")
    with frame.Batch() as held:
        made_here = held.tmp / "case"
        made_here.mkdir()
        held.run(["docker", "create", "--name", "mine", IMAGE], capture_output=True, check=True)
        assert held.run(["docker", "cp", f"{made_here}/.", "mine:/t"], capture_output=True,
                        allow=[made_here]).returncode == 0


def test_the_questions_and_the_volumes_of_a_batch_pass_only_as_its_own(tools):
    with frame.Batch() as held:
        assert held.checked(frame.read_command(["docker", "info", "--format", "{{.CgroupDriver}}"])) == [
            "info", "--format", "{{.CgroupDriver}}"]
        assert held.checked(frame.read_command(["docker", "image", "inspect", IMAGE])) == ["image", "inspect", IMAGE]
        assert held.run(["docker", "volume", "create", "v1"], capture_output=True).returncode == 0
        assert held.run(["docker", "volume", "rm", "--force", "v1"], capture_output=True).returncode == 0
        assert tools.volumes() == []
        # a volume whose name the batch keeps but whose mark is another's, and one marked as the batch's that it did
        # not make
        (held.folder / "volumes" / "v2").write_text("")
        tools.add_volume("v2", {"dodam.frame.run": "b" * 32})
        tools.add_volume("v3", {"dodam.frame.run": held.run_id})
        for name in ("v2", "v3"):
            assert _checked_said(held, ["docker", "volume", "rm", name]) == ("not_own", f"{name} is not a volume of this batch")
            assert _checked_said(held, ["docker", "create", "--volume", f"{name}:/v", IMAGE]) == (
                "mount", f"the volume {name} was not made by this batch")
        _use(tools, docker=f"{NOWHERE}/docker")
        assert _checked_said(held, ["docker", "volume", "create", "v4"]) == (
            "not_own", "a volume named v4 is there already, or the tool did not answer")
        assert not (held.folder / "volumes" / "v4").exists()


# --- the folders of this computer ----------------------------------------------------------------------------------------

def test_the_sensitive_names_and_the_names_never_on_the_way_are_these():
    assert frame.SENSITIVE == (".dodam", ".dodam-desk", ".ssh", ".gnupg", ".aws", ".config", ".docker", ".colima",
                               ".claude", ".codex", ".gemini", ".orca", ".kube", ".netrc", "Library", ".git-credentials")
    assert frame.NEVER_ON_THE_WAY == ("dodam-frame", "dodam-gemini", "claude-", "git-credentials", ".dodam",
                                      ".dodam-desk", ".ssh", ".gnupg", ".aws", ".config", ".docker", ".colima", ".claude",
                                      ".codex", ".gemini", ".orca", ".kube", ".netrc", ".git-credentials")


def test_each_refusal_of_a_named_folder_says_its_own_words(tools, tmp_path, monkeypatch):
    area = _area()
    try:
        plain = area / "plain"
        plain.write_text("")
        assert _mount_said(plain) == f"{plain} is not a folder of this account"
        assert _mount_said(area / "missing") == f"{area / 'missing'} is not a folder of this account"
        for name in ("git-credentials-x", "dodam-gemini-1"):
            (area / name).mkdir()
            assert _mount_said(area / name) == f"{area / name} lies in a folder of another run, job or session, or a sensitive one"
        (area / "Library-x").mkdir()
        assert _mount_said(area / "Library-x") is None
        # the home folder, a folder above it and a sensitive folder, with a home of the test's own
        fake = area / "home"
        (fake / "Library" / "x").mkdir(parents=True)
        (fake / "work").mkdir()
        monkeypatch.setattr(frame, "home", lambda: fake)
        for named in (fake, area, fake / "Library" / "x"):
            assert _mount_said(named) == f"{named} is the home folder, above it, or a sensitive folder"
        assert _mount_said(fake / "work") is None  # below the temporary area
        # neither below the temporary area nor in a work tree: a .git above the home folder makes no work tree
        monkeypatch.setattr(frame, "_temporary_roots", lambda: [])
        assert _mount_said(fake / "work") == f"{fake / 'work'} is neither inside a work tree nor below the temporary area"
        (area / ".git").mkdir()  # a work tree that holds the home folder is none
        assert _mount_said(fake / "work") == f"{fake / 'work'} is neither inside a work tree nor below the temporary area"
        (area / "tree" / ".git").mkdir(parents=True)
        (area / "tree" / "in").mkdir()
        assert _mount_said(area / "tree" / "in") is None  # in a work tree that holds no home folder
        monkeypatch.setattr(frame, "_temporary_roots", lambda: [area / "tree"])
        assert _mount_said(area / "tree") == f"{area / 'tree'} is the temporary area itself"
        # a folder of another account
        monkeypatch.setattr(frame.os, "getuid", lambda: os.stat(area).st_uid + 1)
        assert _mount_said(area / "tree") == f"{area / 'tree'} is not a folder of this account"
    finally:
        shutil.rmtree(area, ignore_errors=True)


def test_a_folder_below_var_tmp_is_refused_by_its_own_words(tools):
    below = Path(os.path.realpath(tempfile.mkdtemp(prefix="frame-lines-", dir="/var/tmp")))
    try:
        assert _mount_said(below) == f"{below} lies below /var/tmp"
    finally:
        shutil.rmtree(below, ignore_errors=True)


def test_a_socket_is_never_mounted_or_copied_but_may_lie_in_a_copied_folder(tools):
    area = _area("fl-")
    try:
        held = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        held.bind(str(area / "s"))
        try:
            with pytest.raises(frame.FrameRefused) as said:
                frame._host_path_allowed(str(area / "s"), [area])
            assert said.value.said == {"refused": True, "reason": "mount", "message": f"{area / 's'} is a socket"}
            assert frame._host_path_allowed(str(area), [area]) == area
            frame.run(["docker", "create", "--name", "mine", IMAGE], capture_output=True, check=True)
            assert refused(["docker", "cp", f"{area}/.", "mine:/t"], allow=[area]) is None
        finally:
            held.close()
    finally:
        shutil.rmtree(area, ignore_errors=True)


def test_a_copy_names_one_container_of_the_batch_and_a_side_of_this_computer_in_the_allowed_folders(tools, tmp_path,
                                                                                                    monkeypatch):
    frame.run(["docker", "create", "--name", "mine", IMAGE], capture_output=True, check=True)
    frame.run(["docker", "create", "--name", "also", IMAGE], capture_output=True, check=True)
    given = tmp_path / "given"
    (given / "in").mkdir(parents=True)
    words = ("value", "a copy goes between this computer and one container of this batch")
    with frame.batch() as held:
        assert _checked_said(held, ["docker", "cp", "mine:/x", "also:/y"]) == words
        assert _checked_said(held, ["docker", "cp", f"{given}/a", f"{given}/b"], allow=[given]) == words
        assert _checked_said(held, ["docker", "cp", "mine:x", str(given)], allow=[given]) == (
            "value", "the path in the container, 'x', is not absolute")
        assert _checked_said(held, ["docker", "cp", "other:/x", str(given)], allow=[given]) == (
            "not_own", "other is not a container of this batch")
        # a path of this computer is named absolute: a relative one is refused, never read against the working folder
        monkeypatch.chdir(given)
        assert refused(["docker", "cp", "mine:/x", "in"], allow=[given]) == "value"
        assert refused(["docker", "cp", "mine:/x", f"{given}/in"], allow=[given]) is None
        assert tools.calls()[-1][-2:] == ["mine:/x", os.path.realpath(given / "in")]
        # the root of this computer, with or without the dot that copies what a folder holds, is in no allowed folder
        assert refused(["docker", "cp", "mine:/x", "/."], allow=[given]) == "mount"
        assert refused(["docker", "cp", "/.", "mine:/x"], allow=[given]) == "mount"
        assert refused(["docker", "cp", "mine:/x", "/"], allow=[given]) == "mount"
        # a link below a copied folder that leads out of the allowed folders
        (given / "in" / "out").symlink_to(ACCOUNT_HOME)
        assert refused(["docker", "cp", f"{given}/.", "mine:/x"], allow=[given]) == "mount"


def test_the_record_of_a_batch_is_written_once_whatever_becomes_of_its_folder(tools):
    with frame.Batch() as held:
        held.run(["docker", "create", IMAGE], capture_output=True, check=True)
        os.chmod(held.folder, 0o500)  # a program of the batch, as the same account, takes writes away
        try:
            assert held.run(["docker", "create", "--name", "b", IMAGE], capture_output=True).returncode in (0, 125)
        except frame.FrameRefused as refusal:
            raise AssertionError(f"a second start was refused: {refusal.said}") from None
        finally:
            os.chmod(held.folder, 0o700)



# --- the records of batches, and what earlier batches left ---------------------------------------------------------------

def _record(root: Path, run: str, state) -> Path:
    folder = root / "runs" / run
    folder.mkdir(parents=True)
    if state is not None:
        (folder / "state.json").write_text(state if isinstance(state, str) else json.dumps(state), encoding="utf-8")
    return folder


def _age(folder: Path, seconds: float) -> None:
    then = time.time() - seconds
    os.utime(folder, (then, then))


def test_a_record_that_cannot_be_read_or_is_not_an_object_is_none(tmp_path):
    for n, text in enumerate(("{", "[1]", '"x"')):
        assert frame._read_state(_record(tmp_path, f"{n:032x}", text)) is None
    assert frame._read_state(_record(tmp_path, "f" * 32, None)) is None
    folder = _record(tmp_path, "e" * 32, None)
    (folder / "state.json").mkdir()
    assert frame._read_state(folder) is None
    assert frame._read_state(_record(tmp_path, "d" * 32, {"a": 1})) == {"a": 1}


def test_what_earlier_batches_left_is_cleaned_only_when_their_process_is_gone(tools, tmp_path, capsys):
    root = tmp_path / "root"
    me = os.getpid()
    young = _record(root, "1" * 32, "[1]")
    _age(young, 3500)
    old = _record(root, "2" * 32, "[1]")
    _age(old, 3700)
    old_unread = _record(root, "3" * 32, None)
    _age(old_unread, 3700)
    not_a_run = _record(root, "g" * 32, None)
    _age(not_a_run, 3700)
    live = _record(root, "4" * 32, {"pid": me, "started": frame.started_at(me)})
    dead = _record(root, "5" * 32, {"pid": _dead_pid(), "started": "Thu Jan  1 00:00:00 1970"})
    own = _record(root, "6" * 32, {"pid": _dead_pid(), "started": "Thu Jan  1 00:00:00 1970"})
    capsys.readouterr()
    frame.clean_earlier(root, own="6" * 32)
    assert sorted(p.name for p in (root / "runs").iterdir()) == ["1" * 32, "4" * 32, "6" * 32, "g" * 32]
    assert _frame_lines(capsys.readouterr().err) == [{"cleaned": "5" * 32}]


COLLECT_DOCKER = r'''
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
said = json.load(open(os.path.join(here, "answers.json"), encoding="utf-8"))
args = sys.argv[1:]
with open(os.path.join(here, "calls.jsonl"), "a", encoding="utf-8") as handle:
    handle.write(json.dumps(args) + "\n")
key = " ".join(args[:2]) if args[:1] == ["volume"] else args[0]
if key in said.get("silent", []):  # a call that does not answer in its time
    import time
    time.sleep(60)
if key in ("inspect", "volume inspect"):
    label = said.get(key, {}).get(args[-1])
    if label is None:
        sys.exit(1)
    if isinstance(label, list):  # an answer with its code
        sys.stdout.write(label[1])
        sys.exit(label[0])
    print(label)
    sys.exit(0)
code, out = said.get(key, [0, ""])
sys.stdout.write(out)
sys.exit(code)
'''


class _Answering:
    """A container tool that answers what a test sets, command by command, and keeps what it was asked."""

    def __init__(self, folder: Path, answers: dict):
        self.folder = folder
        folder.mkdir(parents=True)
        (folder / "answers.json").write_text(json.dumps(answers), encoding="utf-8")
        self.path = _program(folder / "docker", COLLECT_DOCKER)

    def calls(self) -> list[list[str]]:
        place = self.folder / "calls.jsonl"
        return [json.loads(line) for line in place.read_text().splitlines()] if place.exists() else []


def _run_folder(tmp_path: Path, cids=(), volumes=(), made=False) -> Path:
    folder = tmp_path / "run"
    for name in ("cids", "volumes"):
        (folder / name).mkdir(parents=True)
    for n, ident in enumerate(cids):
        (folder / "cids" / f"c{n}").write_text(ident + "\n")
    for name in volumes:
        (folder / "volumes" / name).write_text("")
    (folder / "state.json").write_text(json.dumps({"made": made}))
    return folder


def test_a_batch_is_collected_by_the_ids_it_holds_and_lists_and_only_those_that_carry_its_mark(tools, tmp_path):
    folder = _run_folder(tmp_path, cids=[FIRST, "short"], volumes=["v1", "v2"])
    tool = _Answering(tmp_path / "tool", {"ps": [0, f"{SECOND}\nnot-an-id\n"],
                                          "inspect": {FIRST: RUN, SECOND: "c" * 32, "short": RUN},
                                          "volume inspect": {"v1": RUN, "v2": "c" * 32}})
    _use(tools, docker=tool.path)
    assert frame.collect(folder, RUN) is True
    calls = tool.calls()
    assert calls[0] == ["ps", "--all", "--quiet", "--no-trunc", "--filter", f"label=dodam.frame.run={RUN}"]
    assert [c[-1] for c in calls if c[:1] == ["inspect"]] == [FIRST, SECOND]
    assert [c for c in calls if c[:1] == ["rm"]] == [["rm", "--force", "--", FIRST]]
    assert [c for c in calls if c[:2] == ["volume", "rm"]] == [["volume", "rm", "--force", "--", "v1"]]


@pytest.mark.parametrize("answers, whole", [
    ({"inspect": {FIRST: RUN}, "rm": [1, ""]}, False),
    ({"inspect": {FIRST: RUN}, "volume inspect": {"v1": RUN}, "volume rm": [1, ""]}, False),
    ({"inspect": {FIRST: RUN}, "volume inspect": {"v1": RUN}}, True),
])
def test_a_removal_that_fails_leaves_the_batch_not_whole(tools, tmp_path, answers, whole):
    folder = _run_folder(tmp_path, cids=[FIRST], volumes=["v1"])
    _use(tools, docker=_Answering(tmp_path / "tool", answers).path)
    assert frame.collect(folder, RUN) is whole


def test_a_tool_that_does_not_answer_the_listing_leaves_the_batch_and_says_so(tools, tmp_path, capsys):
    folder = _run_folder(tmp_path, made=True)
    tool = _Answering(tmp_path / "tool", {"ps": [1, ""]})
    _use(tools, docker=tool.path)
    capsys.readouterr()
    assert frame.collect(folder, RUN) is False
    assert _frame_lines(capsys.readouterr().err) == [{"collect": "the container tool did not answer", "run": RUN}]
    assert [c[:1] for c in tool.calls()] == [["ps"]]


def test_a_batch_that_named_and_made_nothing_asks_the_tool_nothing(tools, tmp_path):
    folder = _run_folder(tmp_path)
    tool = _Answering(tmp_path / "tool", {})
    _use(tools, docker=tool.path)
    assert frame.collect(folder, RUN) is True
    assert tool.calls() == []


def test_a_mark_is_read_only_from_an_answer_that_succeeded(tools, tmp_path):
    for given in (_printing(tmp_path / "failing", RUN + "\n", code=1), f"{NOWHERE}/docker"):
        _use(tools, docker=given)
        assert frame._label_of("x") is None
        assert frame._volume_label_of("x") is None
    _use(tools)
    held = frame.Batch().open()
    try:
        held.run_id = RUN  # what the failing tool prints is this batch's mark
        _use(tools, docker=_printing(tmp_path / "failing", RUN + "\n", code=1))
        (held.folder / "volumes" / "v").write_text("")
        for words in (["docker", "start", "x"], ["docker", "rm", "--force", "x"], ["docker", "inspect", "x"]):
            assert _checked_said(held, words) == ("not_own", "x is not a container of this batch"), words
        assert _checked_said(held, ["docker", "volume", "rm", "v"]) == ("not_own", "v is not a volume of this batch")
    finally:
        _use(tools)
        (held.folder / "volumes" / "v").unlink()
        held.close()


def test_a_batch_removes_nothing_whose_mark_comes_from_an_answer_that_failed(tools, tmp_path):
    folder = _run_folder(tmp_path, cids=[FIRST], volumes=["v1"])
    tool = _Answering(tmp_path / "tool", {"inspect": {FIRST: [1, RUN + "\n"]}, "volume inspect": {"v1": [1, RUN + "\n"]}})
    _use(tools, docker=tool.path)
    assert frame.collect(folder, RUN) is True
    assert [c[:2] for c in tool.calls()] == [["ps", "--all"], ["inspect", "--type"], ["volume", "inspect"]]


# --- ending a group of programs ----------------------------------------------------------------------------------------

GROUP = 4_300_000


def _groups(monkeypatch, *, exists: bool, group: bool, start: str | None, ends_on: int | None,
            refuses: int | None = None, starts: list | None = None) -> list[tuple[int, int]]:
    """The signals sent to groups, by a spy. The table names a living member of the group until the signal named in
    ends_on has been sent (never, with None); a signal named in refuses is refused. The leader's start is start, or the
    next of starts at each reading."""
    sent: list[tuple[int, int]] = []

    def killpg(pgid: int, sig: int) -> None:
        if sig == 0:
            if ends_on is not None and ends_on in [s for _, s in sent]:
                raise ProcessLookupError
            return
        sent.append((pgid, sig))
        if sig == refuses:
            raise PermissionError
    monkeypatch.setattr(frame.os, "killpg", killpg)
    monkeypatch.setattr(frame, "_exists", lambda pid: exists)
    monkeypatch.setattr(frame, "_group_exists", lambda pgid: group)
    monkeypatch.setattr(frame, "started_at", (lambda pid: starts.pop(0)) if starts is not None else (lambda pid: start))
    monkeypatch.setattr(frame, "group_members", lambda pgid: [] if ends_on in [s for _, s in sent] else [pgid + 7])
    return sent


@pytest.mark.parametrize("pgid, started", [(None, "s"), (0, "s"), (1, "s"), (GROUP, None)])
def test_no_group_is_signalled_without_a_number_above_one_and_a_start(monkeypatch, pgid, started):
    sent = _groups(monkeypatch, exists=True, group=True, start="s", ends_on=signal.SIGTERM)
    frame.end_group(pgid, started, grace=0.1)
    assert sent == []


@pytest.mark.parametrize("exists, group, start, sent_signals, said", [
    (True, True, "s", [signal.SIGTERM], False),           # the leader lives and started when the record says
    (True, True, "other", [], False),                     # a living leader of another start
    (True, True, None, [], False),                        # a living leader whose start cannot be read
    (False, True, None, [], True),                        # the leader gone and a group with its number there
    (False, False, None, [], False),                      # the leader gone and no such group
], ids=["confirmed", "another start", "start unread", "gone, a group there", "gone, no group"])
def test_a_recorded_group_gets_a_signal_only_while_its_leader_is_confirmed(monkeypatch, exists, group, start,
                                                                           sent_signals, said):
    """One criterion: a signal goes to a number only when a process holds it and is confirmed to have started when
    the record says. A leader that is gone gets nothing, nor does a group with its number: that such a group exists
    is said in one line, and nothing is said where none exists."""
    told = []
    monkeypatch.setattr(frame, "_say", told.append)
    sent = _groups(monkeypatch, exists=exists, group=group, start=start, ends_on=signal.SIGTERM)
    frame.end_group(GROUP, "s", grace=0.1, run=RUN)
    assert sent == [(GROUP, s) for s in sent_signals]
    assert told == ([{"group": "a group with the recorded number exists and got no signal", "run": RUN,
                      "pgid": GROUP}] if said else [])


@pytest.mark.parametrize("starts, sent_signals", [
    (["s", None], [signal.SIGTERM]),                      # the leader gone after TERM: no KILL
    (["s", "s"], [signal.SIGTERM, signal.SIGKILL]),       # the leader held as a zombie, a member still living
    (["s", "other"], [signal.SIGTERM]),                   # the number another program's by the KILL
], ids=["gone after TERM", "held with a living member", "another program's by then"])
def test_the_leader_is_confirmed_again_before_the_kill(monkeypatch, starts, sent_signals):
    sent = _groups(monkeypatch, exists=True, group=True, start=None, ends_on=signal.SIGKILL, starts=list(starts))
    frame.end_group(GROUP, "s", grace=0.1)
    assert sent == [(GROUP, s) for s in sent_signals]


def test_a_group_that_does_not_end_when_asked_is_made_to_after_the_grace_of_the_settings(monkeypatch):
    monkeypatch.setitem(frame.SETTINGS, "end_seconds", 0.1)
    sent = _groups(monkeypatch, exists=True, group=True, start="s", ends_on=signal.SIGKILL)
    began = time.monotonic()
    frame.end_group(GROUP, "s")
    assert sent == [(GROUP, signal.SIGTERM), (GROUP, signal.SIGKILL)]
    assert time.monotonic() - began < 2


def test_a_group_that_cannot_be_signalled_is_left(monkeypatch):
    sent = _groups(monkeypatch, exists=True, group=True, start="s", ends_on=None, refuses=signal.SIGTERM)
    frame.end_group(GROUP, "s", grace=0.1)
    assert sent == [(GROUP, signal.SIGTERM)]


# --- giving space back ------------------------------------------------------------------------------------------------

def test_space_is_given_back_only_on_this_computer_with_the_machine_running_and_no_container_running(tools, tmp_path,
                                                                                                     monkeypatch, capsys):
    frame.give_space_back()  # elsewhere than this computer
    assert tools.machine_calls() == [] and tools.calls() == []
    monkeypatch.setattr(frame, "PLATFORM", "darwin")
    (tools.data / "machine-running").unlink()
    frame.give_space_back()
    assert tools.machine_calls() == [["status"]] and tools.calls() == []
    (tools.data / "machine-running").write_text("")
    tools.add_container(FIRST, {}, running=True)
    frame.give_space_back()
    assert tools.machine_calls() == [["status"], ["status"]] and tools.calls() == [["ps", "--quiet"]]
    (tools.data / "containers.json").write_text("[]")
    capsys.readouterr()
    frame.give_space_back()
    assert tools.machine_calls()[2:] == [["status"], ["ssh", "--", "sudo", "fstrim", "-a"]]
    assert _frame_lines(capsys.readouterr().err) == []
    (tools.data / "down").write_text("")  # the container tool does not answer
    frame.give_space_back()
    assert tools.machine_calls()[4:] == [["status"]]
    (tools.data / "down").unlink()
    _use(tools, colima=_program(tmp_path / "colima", "import sys\nsys.exit(sys.argv[1] != 'status')\n"))
    frame.give_space_back()
    assert _frame_lines(capsys.readouterr().err) == [{"trim": "the container machine's disk was not trimmed"}]


def test_a_batch_that_made_a_container_by_another_way_gives_space_back_at_its_end(tools, monkeypatch):
    monkeypatch.setattr(frame, "PLATFORM", "darwin")
    monkeypatch.setattr(frame, "free_disk", lambda path: 100 * GIB)
    monkeypatch.setitem(frame.SETTINGS, "every_seconds", 3600)
    with frame.Batch():
        pass
    assert tools.machine_calls() == []
    with frame.Batch() as held:
        held.made()
        assert frame._read_state(held.folder)["made"] is True
        assert frame._read_state(held.folder)["by_other_way"] is True
    assert tools.machine_calls() == [["status"], ["ssh", "--", "sudo", "fstrim", "-a"]]


# --- a batch's edges ----------------------------------------------------------------------------------------------------

def test_the_programs_of_a_batch_get_its_run_and_its_temporary_folder_and_the_command_only_when_it_has_one(tools,
                                                                                                         monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    with frame.Batch() as held:
        assert not (held.folder / "bin" / "docker").exists()
        assert held.env() == {"DODAM_FRAME_RUN": held.run_id, "TMPDIR": str(held.tmp)}
    with frame.Batch(shim=True) as held:
        assert held.env() == {"DODAM_FRAME_RUN": held.run_id, "TMPDIR": str(held.tmp),
                              "PATH": f"{held.folder / 'bin'}:/usr/bin:/bin"}
        assert (held.folder / "bin" / "docker").read_text().endswith(f"sys.exit(frame.shim({str(held.folder)!r}, 'check', sys.argv[1:]))\n")
    with frame.Batch(shim="refuse") as held:
        assert (held.folder / "bin" / "docker").read_text().endswith(f"sys.exit(frame.shim({str(held.folder)!r}, 'refuse', sys.argv[1:]))\n")


def test_closing_a_batch_that_never_opened_removes_nothing(tools, tmp_path, monkeypatch):
    here = tmp_path / "here"
    here.mkdir()
    (here / "marker").write_text("")
    monkeypatch.chdir(here)
    frame.Batch().close()
    assert sorted(p.name for p in here.iterdir()) == ["marker"]


def test_what_cannot_be_removed_in_a_batchs_folder_does_not_keep_its_end_from_letting_the_lock_go(tools):
    held = frame.Batch().open()
    stuck = held.tmp / "kept"
    (stuck / "in").mkdir(parents=True)
    stuck.chmod(0o500)
    try:
        held.close()
        with frame.Batch():
            pass
    finally:
        stuck.chmod(0o700)


def test_the_frames_state_folder_is_made_by_it_and_is_this_users_alone(tools, tmp_path, monkeypatch):
    def unsafe(root) -> str:
        monkeypatch.setattr(frame, "ROOT", root)
        with pytest.raises(frame.FrameRefused) as said:
            frame._safe_root()
        assert said.value.said["reason"] == "root_unsafe"
        return said.value.said["message"]
    unsafe_words = "is a link, not a folder, not this user's, or open to others"
    assert unsafe(tmp_path / "no" / "root").startswith("the frame's state folder cannot be made: ")
    (tmp_path / "file").write_text("")
    assert unsafe(tmp_path / "file") == f"the frame's state folder {tmp_path / 'file'} {unsafe_words}"
    (tmp_path / "real").mkdir(mode=0o700)
    (tmp_path / "link").symlink_to(tmp_path / "real")
    assert unsafe(tmp_path / "link") == f"the frame's state folder {tmp_path / 'link'} {unsafe_words}"
    (tmp_path / "open").mkdir()
    (tmp_path / "open").chmod(0o750)
    assert unsafe(tmp_path / "open") == f"the frame's state folder {tmp_path / 'open'} {unsafe_words}"
    real_getuid = os.getuid
    monkeypatch.setattr(frame.os, "getuid", lambda: real_getuid() + 1)
    assert unsafe(tmp_path / "real") == f"the frame's state folder {tmp_path / 'real'} {unsafe_words}"
    monkeypatch.setattr(frame.os, "getuid", real_getuid)
    monkeypatch.setattr(frame, "ROOT", tmp_path / "made")
    assert frame._safe_root() == tmp_path / "made"
    assert stat_mode(tmp_path / "made") == 0o700 and stat_mode(tmp_path / "made" / "runs") == 0o700


def stat_mode(path: Path) -> int:
    return os.stat(path).st_mode & 0o777


def test_the_frame_run_this_process_is_inside_lends_its_temporary_folder_from_the_frames_own_place(tools, tmp_path,
                                                                                                  monkeypatch):
    root = tmp_path / "dodam-frame-own"
    monkeypatch.setattr(frame, "default_root", lambda: root)
    folder = _record(root, RUN, {"pid": os.getpid(), "started": frame.started_at(os.getpid())})
    (folder / "tmp").mkdir()
    monkeypatch.setenv("DODAM_FRAME_RUN", RUN)
    assert frame._outer_temporary() == [Path(os.path.realpath(folder / "tmp"))]
    monkeypatch.setenv("DODAM_FRAME_RUN", RUN + "0")
    assert frame._outer_temporary() == []
    monkeypatch.setenv("DODAM_FRAME_RUN", RUN)
    (folder / "state.json").write_text(json.dumps({"pid": os.getpid(), "started": "Thu Jan  1 00:00:00 1970"}))
    assert frame._outer_temporary() == []
    (folder / "state.json").unlink()
    assert frame._outer_temporary() == []


# --- the batch of a process, the questions, a block of work ------------------------------------------------------------

def test_without_the_tool_at_its_place_a_command_is_refused_and_nothing_is_started(tools, tmp_path):
    plain = tmp_path / "plain"
    plain.write_text("")
    for missing in ("", f"{NOWHERE}/docker", str(plain)):
        _use(tools, docker=missing)
        assert refused(["docker", "info", "--format", "{{.MemTotal}}"]) == "no_tool", missing
        assert refused(["docker", "create", IMAGE]) == "no_tool", missing
        frame.close()


def test_a_question_takes_no_lock_and_opens_no_batch_unless_it_names_a_folder(tools, tmp_path):
    assert frame.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode == 0
    assert frame.run(["docker", "info", "--format", "{{.MemTotal}}"], capture_output=True).returncode == 0
    assert frame.current() is None and not (frame.ROOT / "lock").exists()
    given = tmp_path / "given"
    given.mkdir()
    frame.run(["docker", "info", "--format", "{{.MemTotal}}"], capture_output=True, allow=[given])
    assert isinstance(frame.current(), frame.Batch) and (frame.ROOT / "lock").exists()


def test_a_batch_whose_record_says_it_stopped_starts_nothing(tools):
    with frame.Batch() as held:
        state = frame._read_state(held.folder)
        state["stopped"] = "fseventsd"
        frame._write_state(held.folder, state)
        with pytest.raises(frame.FrameStopped) as said:
            held.run(["docker", "create", IMAGE], capture_output=True)
        assert said.value.said == {"refused": True, "reason": "fseventsd",
                                   "message": "fseventsd holds more memory than the line"}


def test_a_block_of_work_takes_the_batch_already_open_or_one_of_its_own_that_ends_with_it(tools, monkeypatch):
    with frame.batch() as first:
        assert frame.current() is first
        with frame.batch() as inner:
            assert inner is first
        assert frame.current() is first
    assert frame.current() is None and first._closed
    with frame.batch() as second:
        frame.close()  # the block's batch ended inside it, and the process opened another
        frame.run(["docker", "create", IMAGE], capture_output=True, check=True)
        other = frame.current()
        assert other is not second
    assert frame.current() is other and not other._closed
    frame.close()
    with frame.Batch() as held:
        monkeypatch.setenv("DODAM_FRAME_RUN", held.run_id)
        with frame.batch() as joined:
            assert isinstance(joined, frame.Joined) and joined.run_id == held.run_id
        assert frame.current() is None


def test_a_batch_of_a_process_ends_it_at_a_request_to_end_unless_the_process_answers_that_itself(tools, handlers):
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    _bounded(lambda: frame.run(["docker", "create", IMAGE], capture_output=True, check=True), 30)  # not the main thread
    assert signal.getsignal(signal.SIGTERM) == signal.SIG_DFL
    frame.close()
    frame.run(["docker", "create", IMAGE], capture_output=True, check=True)
    assert signal.getsignal(signal.SIGTERM) == frame._on_term
    frame.close()

    def own(signum, frame_):
        pass
    signal.signal(signal.SIGTERM, own)
    frame.run(["docker", "create", IMAGE], capture_output=True, check=True)
    assert signal.getsignal(signal.SIGTERM) == own
    with pytest.raises(SystemExit) as ended:
        frame._on_term(signal.SIGTERM, None)
    assert ended.value.code == 143


ENDED_PROGRAM = r'''
import json, sys, time
from pathlib import Path
from dodambench import frame
frame.ROOT = Path(sys.argv[1])
frame.PLATFORM = "linux"
frame.use_tools(**json.loads(sys.argv[2]))
frame.run(["docker", "create", "dodam-bench/python:dev"], capture_output=True, check=True)
print("made", flush=True)
time.sleep(60)
'''


def test_a_program_asked_to_end_ends_its_batch_with_it(tools, tmp_path):
    root = tmp_path / "child-root"
    child = subprocess.Popen([sys.executable, "-c", ENDED_PROGRAM, str(root), json.dumps(tools.tools())], cwd=BENCH,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline() == "made\n"
        child.send_signal(signal.SIGTERM)
        assert child.wait(30) == 143
    finally:
        child.kill()
        child.wait()
    assert list((root / "runs").iterdir()) == []
    assert tools.containers() == []


def test_the_command_on_the_path_without_the_tool_at_its_place_says_there_is_no_batch_or_tool(tools):
    _use(tools, docker=f"{NOWHERE}/docker")
    with frame.Batch(shim=True) as held:
        done = subprocess.run([str(held.folder / "bin" / "docker"), "info", "--format", "{{.MemTotal}}"],
                              capture_output=True, text=True, timeout=60)
    assert done.returncode == 2
    assert json.loads(done.stderr.strip().splitlines()[-1]) == {
        "refused": True, "reason": "no_batch", "message": "the frame's batch or the container tool is not there"}


# --- the frame's diagnostic line ---------------------------------------------------------------------------------------

def test_a_diagnostic_line_is_written_out_when_it_is_said_whatever_stream_holds_the_place_of_stderr(monkeypatch):
    raw = io.BytesIO()
    stream = io.TextIOWrapper(io.BufferedWriter(raw, buffer_size=1 << 16), encoding="utf-8")
    monkeypatch.setattr(sys, "stderr", stream)
    frame._say({"a": 1})
    assert raw.getvalue() == b'{"frame": {"a": 1}}\n'
    stream.close()
    frame._say({"b": 2})  # a closed stream: nothing raised


# --- the account's temporary folder -------------------------------------------------------------------------------------

def test_the_accounts_temporary_folder_is_asked_of_the_tool_at_its_fixed_place_on_this_computer_only(tools, tmp_path,
                                                                                                    monkeypatch):
    base = sorted({Path(os.path.realpath("/tmp")), Path(os.path.realpath("/private/tmp"))})
    mine = _area("getconf-")
    try:
        monkeypatch.setattr(frame, "PLATFORM", "darwin")
        _use(tools, getconf=_printing(tmp_path / "getconf", f"{mine}/\n"))
        assert frame._temporary_roots() == sorted({*base, mine})
        assert _mount_said(mine) == f"{mine} is the temporary area itself"
        for name, out, code in (("failing", f"{mine}\n", 1), ("relative", "relative/x\n", 0)):
            _use(tools, getconf=_printing(tmp_path / name, out, code=code))
            assert frame._temporary_roots() == base, name
        _use(tools, getconf=f"{NOWHERE}/getconf")
        assert frame._temporary_roots() == base
        asked = tmp_path / "asked"
        _use(tools, getconf=_program(tmp_path / "telling", f"open({str(asked)!r}, 'w').write('1')\nprint({str(mine)!r})\n"))
        assert frame._temporary_roots() == sorted({*base, mine}) and asked.exists()
        asked.unlink()
        monkeypatch.setattr(frame, "PLATFORM", "linux")
        assert frame._temporary_roots() == base and not asked.exists()
    finally:
        shutil.rmtree(mine, ignore_errors=True)



# --- the command: a program in a batch of its own ----------------------------------------------------------------------

def _python(code: str, *args: str) -> list[str]:
    return [sys.executable, "-c", code, *args]


def test_the_command_gives_back_the_programs_code_or_the_signal_that_ended_it(tools, handlers, capsys):
    assert frame.run_command(_python("import sys; sys.exit(7)"), []) == 7
    assert frame.run_command(_python("import os, signal; os.kill(os.getpid(), signal.SIGKILL)"), []) == 137
    capsys.readouterr()
    assert frame.run_command([f"{NOWHERE}/program"], []) == 2
    said = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert (said["refused"], said["reason"]) == (True, "command")
    assert list((frame.ROOT / "runs").iterdir()) == []


def test_the_command_says_why_its_batch_did_not_open(tools, handlers, tmp_path, monkeypatch, capsys):
    (tmp_path / "file").write_text("")
    monkeypatch.setattr(frame, "ROOT", tmp_path / "file")
    capsys.readouterr()
    assert frame.run_command(_python("pass"), []) == 2
    said = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert said == {"refused": True, "reason": "root_unsafe", "message": f"the frame's state folder {tmp_path / 'file'} "
                                                                       "is a link, not a folder, not this user's, or "
                                                                       "open to others"}


def test_in_the_automatic_check_the_programs_container_command_refuses_every_call(tools, handlers, tmp_path):
    out = tmp_path / "said"
    code = ("import subprocess, sys\nr = subprocess.run(['docker', 'ps'], capture_output=True, text=True)\n"
            "open(sys.argv[1], 'w').write(r.stderr)\nsys.exit(r.returncode)\n")
    assert frame.run_command(_python(code, str(out)), [], refuse_all=True) == 2
    assert json.loads(out.read_text()) == {"refused": True, "reason": "refuse_all",
                                           "message": "in the automatic check the container tool is reached only "
                                                      "through the frame's code"}
    assert tools.calls() == []


def test_a_line_crossed_while_the_program_runs_ends_it_and_the_command_says_so(tools, handlers, monkeypatch, capsys):
    monkeypatch.setattr(frame, "PLATFORM", "darwin")
    monkeypatch.setattr(frame, "free_disk", lambda path: 100 * GIB)
    monkeypatch.setitem(frame.SETTINGS, "every_seconds", 0.05)
    monkeypatch.setitem(frame.SETTINGS, "end_seconds", 0.5)
    pressure = tools.data / "pressure"
    # the program crosses the line itself, and does not end when asked: it is made to after the grace
    code = (f"import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nopen({str(pressure)!r}, 'w').write('2')\n"
            "time.sleep(60)\n")
    capsys.readouterr()
    began = time.monotonic()
    assert frame.run_command(_python(code), []) == 3
    assert time.monotonic() - began < 20
    lines = capsys.readouterr().err.strip().splitlines()
    assert json.loads(lines[-1]) == {"stopped": "pressure", "message": "memory pressure reached the line"}


def test_what_the_program_leaves_in_its_group_is_ended_at_its_end_without_waiting_for_the_grace(tools, handlers,
                                                                                                tmp_path, monkeypatch):
    monkeypatch.setitem(frame.SETTINGS, "end_seconds", 60)
    left = tmp_path / "left"
    code = ("import subprocess, sys\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])\n"
            "open(sys.argv[1], 'w').write(str(child.pid))\n")
    began = time.monotonic()
    assert frame.run_command(_python(code, str(left)), []) == 0
    assert time.monotonic() - began < 10
    pid = int(left.read_text())
    deadline = time.monotonic() + 10
    while frame._exists(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not frame._exists(pid)


def test_a_request_to_end_the_command_ends_its_program_and_is_given_back_as_the_signal(tools, handlers, tmp_path):
    ready = tmp_path / "ready"
    code = (f"import signal, sys, time\nsignal.signal(signal.SIGTERM, lambda s, f: sys.exit(7))\n"
            f"open({str(ready)!r}, 'w').write('1')\ntime.sleep(60)\n")

    def ask_to_end():
        deadline = time.monotonic() + 30
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        os.kill(os.getpid(), signal.SIGTERM)
    asking = threading.Thread(target=ask_to_end, daemon=True)
    asking.start()
    began = time.monotonic()
    assert frame.run_command(_python(code), []) == 143
    assert time.monotonic() - began < 20
    asking.join(5)


def test_no_signal_reaches_the_programs_group_once_the_program_is_reaped(tools, handlers, monkeypatch):
    # the program leaves a child that ends when asked, so that something is sent while the program is held
    command = _python("import subprocess, sys, time\n"
                      "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])\ntime.sleep(0.2)\n")
    sent: list[tuple[int, int, bool]] = []
    state = {"reaped": False, "pid": None}
    real_killpg = os.killpg

    def killpg(pgid, sig):
        sent.append((pgid, sig, state["reaped"]))
        return real_killpg(pgid, sig)

    class Reaping(subprocess.Popen):
        def wait(self, timeout=None):
            code = super().wait(timeout)
            if self.args == command and not state["reaped"]:
                state["reaped"], state["pid"] = True, self.pid
                os.kill(os.getpid(), signal.SIGTERM)  # a request to end that comes just after the reap
            return code
    monkeypatch.setattr(frame.os, "killpg", killpg)
    monkeypatch.setattr(frame.subprocess, "Popen", Reaping)
    assert frame.run_command(command, []) == 143
    assert (state["pid"], signal.SIGTERM, False) in sent  # the spy sees what is sent before the reap
    assert [s for s in sent if s[0] == state["pid"] and s[1] != 0 and s[2]] == []


def test_the_program_is_waited_for_without_being_reaped_before_what_is_left_of_its_group_is_asked_to_end(
        tools, handlers, monkeypatch):
    asked = []
    real_waitid = os.waitid

    def waitid(idtype, ident, options):
        asked.append((idtype, ident, options))
        return real_waitid(idtype, ident, options)
    monkeypatch.setattr(frame.os, "waitid", waitid)
    assert frame.run_command(_python("pass"), []) == 0
    assert len(asked) == 1 and asked[0][0] == os.P_PID and asked[0][2] == os.WEXITED | os.WNOWAIT



def _watched_command(monkeypatch, *, in_wait=None, at_start=None, on_timer=None, on_record=None):
    """The command's signals and its reap, by spies: every os.killpg and os.kill the frame sends (signal 0 left out),
    each with whether the program had been reaped and the test's clock then (once it is reaped nothing is sent for
    real: the number may be another program's); the batch the command opened; what the batch's record held when the
    reap began; what the close was given for the group; and the timers the frame started, kept and never run by
    themselves. in_wait runs inside the reap before it and after it, at_start before the program starts, on_timer when
    a timer is started, on_record once the program's group is recorded."""
    clock = [0.0]
    seen = {"reaped": False, "sent": [], "batches": [], "record": None, "closed_with": [], "timers": [],
            "clock": clock}
    real_killpg, real_kill = os.killpg, os.kill

    def killpg(pgid, sig):
        if sig:
            seen["sent"].append((sig, seen["reaped"], clock[0]))
            if seen["reaped"]:
                return None
        return real_killpg(pgid, sig)

    def kill(pid, sig):
        if sig:
            seen["sent"].append((sig, seen["reaped"], clock[0]))
            if seen["reaped"]:
                return None
        return real_kill(pid, sig)

    class Timer:
        def __init__(self, interval, function, args=None, kwargs=None):
            self.interval, self.function, self.args = interval, function, tuple(args or ())
            self.daemon = False

        def start(self):
            seen["timers"].append(self)
            if on_timer is not None:
                on_timer(seen, self)

    class Recording(frame.Batch):
        def open(self):
            seen["batches"].append(self)
            return super().open()

        def record_group(self, pgid):
            started = super().record_group(pgid)
            if on_record is not None:
                on_record(seen, self)
            return started

    class Reaping(subprocess.Popen):
        """The command's program; every other process (the frame's calls of its tools) is left as it is."""

        def __init__(self, args, *rest, **kwargs):
            self.ours = bool(kwargs.get("start_new_session")) and seen["batches"] != []
            if self.ours and at_start is not None:
                at_start()
            super().__init__(args, *rest, **kwargs)

        def wait(self, timeout=None):
            if not self.ours:
                return super().wait(timeout)
            if seen["record"] is None:
                seen["record"] = frame._read_state(seen["batches"][0].folder)
            if in_wait is not None:
                in_wait(seen, "before")
            code = super().wait(timeout)
            seen["reaped"] = True
            if in_wait is not None:
                in_wait(seen, "after")
            return code
    real_end_group = frame.end_group
    monkeypatch.setattr(frame, "threading", types.SimpleNamespace(**{**vars(threading), "Timer": Timer}))
    monkeypatch.setattr(frame.os, "killpg", killpg)
    monkeypatch.setattr(frame.os, "kill", kill)
    monkeypatch.setattr(frame, "Batch", Recording)
    monkeypatch.setattr(frame.subprocess, "Popen", Reaping)
    monkeypatch.setattr(frame, "end_group", lambda *a, **k: (seen["closed_with"].append(a[:2]), real_end_group(*a, **k)))
    monkeypatch.setattr(frame, "_clock", lambda: clock[0])
    monkeypatch.setattr(frame, "_pause", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    return seen


def test_what_the_program_leaves_gets_term_and_kill_while_it_is_held_and_nothing_after_the_reap(
        tools, handlers, tmp_path, monkeypatch):
    """The program ends and leaves a child that ignores TERM: TERM and, after the grace, KILL go to the group while the
    program is held unreaped; at the reap the record names no group; nothing is sent after the reap, also not by the
    close, which finds no group in the record."""
    monkeypatch.setitem(frame.SETTINGS, "end_seconds", 1)
    seen = _watched_command(monkeypatch)
    left = tmp_path / "left"
    assert frame.run_command(_python(LEAVING_PROGRAM, IGNORING_CHILD, str(left)), []) == 0
    assert [(sig, reaped) for sig, reaped, _ in seen["sent"]] == [(signal.SIGTERM, False), (signal.SIGKILL, False)]
    assert seen["record"] is not None and "pgid" not in seen["record"] and "child_started" not in seen["record"]
    assert seen["closed_with"] == [(None, None)]


def test_a_stop_and_a_signal_after_the_program_has_ended_send_nothing(tools, handlers, monkeypatch):
    """Once the program has ended it is marked so before it is reaped: a stop of the batch that comes then, and a
    signal that comes inside the reap after the program is reaped and before the reap returns, send nothing and start
    nothing; the signal is still given back as the command's end."""
    def in_wait(seen, when):
        if when == "before":
            seen["batches"][0].on_stop("pressure")
        else:
            signal.raise_signal(signal.SIGTERM)
    seen = _watched_command(monkeypatch, in_wait=in_wait)
    assert frame.run_command(_python("pass"), []) == 128 + signal.SIGTERM
    assert seen["sent"] == []
    assert seen["closed_with"] == [(None, None)]


def test_a_program_the_system_reaped_first_gets_nothing_and_its_code_is_given_back(tools, handlers, monkeypatch):
    """Where the wait without reaping finds no program to wait for (reaped already, or reaped by the system), nothing
    is sent: the mark is set (a signal in the reap sends nothing), the record is cleared, and a whole number comes
    back."""
    def waitid(*args):
        raise ChildProcessError
    monkeypatch.setattr(frame.os, "waitid", waitid)
    monkeypatch.setattr(frame, "group_members", lambda pgid: None)  # a reading of the table would send
    seen = _watched_command(monkeypatch, in_wait=lambda seen, when: when == "before" and signal.raise_signal(
        signal.SIGTERM))
    assert frame.run_command(_python("import sys; sys.exit(3)"), []) == 128 + signal.SIGTERM
    assert seen["sent"] == []
    assert seen["record"] is not None and "pgid" not in seen["record"]


@pytest.mark.parametrize("reads, sent", [
    ([[]], []),                                                         # nothing left: no signal at all
    ([None], [signal.SIGTERM, signal.SIGKILL]),                          # the table cannot be read: the whole grace
    ([None, []], [signal.SIGTERM]),                                      # unread, then nothing left: the grace ends
], ids=["nothing left", "table unread", "unread then nothing left"])
def test_what_is_left_of_the_group_is_read_from_the_table_while_the_program_is_held(tools, handlers, monkeypatch,
                                                                                    reads, sent):
    reads = list(reads)
    monkeypatch.setattr(frame, "group_members", lambda pgid: reads.pop(0) if len(reads) > 1 else reads[0])
    seen = _watched_command(monkeypatch)
    assert frame.run_command(_python("pass"), []) == 0
    assert [(sig, reaped) for sig, reaped, _ in seen["sent"]] == [(sig, False) for sig in sent]
    if sent[1:]:
        assert seen["sent"][1][2] == frame.SETTINGS["end_seconds"]  # the KILL at the end of the grace, by the clock


def test_the_grace_is_one_budget_from_the_first_term(tools, handlers, monkeypatch):
    """A signal that came before the program was known asks it to end as soon as it is, five seconds later on the
    test's own clock: TERM, and the grace's deadline is set then, not when the signal came. A second request two
    seconds after sends TERM again and moves no deadline. The program ends; what is left of its group gets no further
    TERM, and its KILL comes at the deadline of the first request."""
    monkeypatch.setitem(frame.SETTINGS, "end_seconds", 4)
    monkeypatch.setattr(frame, "group_members", lambda pgid: [pgid + 7])
    box: dict = {}

    def at_start():
        signal.raise_signal(signal.SIGTERM)  # before the program is known
        box["seen"]["clock"][0] += 5          # it starts five seconds later

    def on_timer(seen, timer):
        if len(seen["timers"]) == 1:
            seen["clock"][0] += 2
            seen["batches"][0].on_stop("pressure")  # a second request, two seconds after the first
    seen = box["seen"] = _watched_command(monkeypatch, at_start=at_start, on_timer=on_timer)
    assert frame.run_command(_python("import time; time.sleep(60)"), []) == 128 + signal.SIGTERM
    assert seen["sent"] == [(signal.SIGTERM, False, 5.0), (signal.SIGTERM, False, 7.0), (signal.SIGKILL, False, 9.0)]


def test_the_grace_kill_of_a_timer_that_fires_once_the_program_has_ended_sends_nothing(tools, handlers, monkeypatch):
    """The grace's KILL is sent by a timer. Fired after the program was marked ended (before its reap) and again after
    the reap, it sends nothing."""
    def in_wait(seen, when):
        [timer] = seen["timers"]
        timer.function(*timer.args)
    seen = _watched_command(monkeypatch, in_wait=in_wait, at_start=lambda: signal.raise_signal(signal.SIGTERM))
    assert frame.run_command(_python("import time; time.sleep(60)"), []) == 128 + signal.SIGTERM
    assert [(sig, reaped) for sig, reaped, _ in seen["sent"]] == [(signal.SIGTERM, False)]


def test_a_record_that_cannot_be_read_during_the_command_is_left_and_nothing_is_sent_by_it(tools, handlers,
                                                                                         monkeypatch):
    """Once the program's group is recorded the batch's record cannot be read: taking the group out of it does nothing
    and says nothing, the program is reaped and its code given back; a signal by the record sends nothing."""
    real_read = frame._read_state
    unread = {"on": False}
    monkeypatch.setattr(frame, "_read_state", lambda folder: None if unread["on"] else real_read(folder))
    told: list = []
    monkeypatch.setattr(frame, "_say", told.append)
    answers = []

    def in_wait(seen, when):
        if when == "before":
            answers.append(seen["batches"][0].signal_recorded(signal.SIGTERM))
    seen = _watched_command(monkeypatch, in_wait=in_wait, on_record=lambda seen, held: unread.update(on=True))
    assert frame.run_command(_python("import sys; sys.exit(3)"), []) == 3
    assert answers == [False]
    assert seen["sent"] == []
    assert told == []


def test_the_mark_waits_for_a_stop_between_its_term_and_the_record_of_its_deadline(tools, handlers, tmp_path,
                                                                                     monkeypatch):
    """A stop's TERM and the record of the grace's deadline are one step under the command's lock. The stop's thread
    is held between them (in its reading of the clock) while the program's leader ends of that TERM and a member that
    ignores it lives on; the command's question for the lock is answered only once the stop sits there, so that no
    order is left to the scheduler. The command must find the lock held when it comes to mark the program ended; then exactly one
    TERM goes to the group, and what is left of it is given the deadline the stop wrote. Verdicts by what happened,
    none by a time."""
    monkeypatch.setitem(frame.SETTINGS, "end_seconds", 4)
    member_ready, leader_ready = tmp_path / "member", tmp_path / "leader"
    main = threading.main_thread()
    events: list = []
    state = {"between": False, "held_once": False, "stopper": None}
    come, in_clock = threading.Event(), threading.Event()
    real_rlock = threading.RLock

    class RecordingLock:
        """The command's lock: asked by the command's own flow once the stop has been asked, it waits until the stop's
        thread sits in its reading of the clock, between its TERM and its deadline, and is then tried without waiting.
        Held: the stop may go on at once. Free: the stop goes on only when the command's flow lets the lock go again,
        after it has read the deadline."""

        def __init__(self):
            self.lock = real_rlock()
            self.release_lets_go = False

        def acquire(self, blocking=True, timeout=-1):
            if threading.current_thread() is main and state["between"]:
                if not in_clock.wait(30):
                    events.append("the stop did not come to its reading of the clock")
                got = self.lock.acquire(blocking=False)
                events.append("free" if got else "held")
                if got:
                    self.release_lets_go = True
                    return True
                come.set()
                return self.lock.acquire()
            return self.lock.acquire(blocking, timeout)

        def release(self):
            self.lock.release()
            if self.release_lets_go and threading.current_thread() is main:
                self.release_lets_go = False
                come.set()

        def __enter__(self):
            return self.acquire()

        def __exit__(self, *exc):
            self.release()

    def in_wait(seen, when):
        if when == "before":
            if state["between"]:
                events.append("reap while between")
            come.set()

    def stopper(held):
        end = time.monotonic() + 30
        while not leader_ready.exists() and time.monotonic() < end:  # the member ignores TERM from here on
            time.sleep(0.01)
        # between from before the stop is asked: the command comes to the mark only once the leader has ended of
        # the stop's TERM, so every question of the command about the lock from then on is seen
        state["between"] = True
        events.append("between")
        held.on_stop("pressure")

    def on_record(seen, held):
        state["stopper"] = threading.Thread(target=stopper, args=(held,), daemon=True)
        state["stopper"].start()
    seen = _watched_command(monkeypatch, in_wait=in_wait, on_record=on_record)
    monkeypatch.setattr(frame, "threading", types.SimpleNamespace(**{**vars(frame.threading), "RLock": RecordingLock}))
    test_clock = frame._clock

    def clock():
        if threading.current_thread() is state["stopper"] and not state["held_once"]:
            state["held_once"] = True
            in_clock.set()
            if not come.wait(30):
                events.append("the command came neither to the lock nor to the reap")
            state["between"] = False
        return test_clock()
    monkeypatch.setattr(frame, "_clock", clock)
    given: list = []
    real_end_held_group = frame._end_held_group
    monkeypatch.setattr(frame, "_end_held_group", lambda pgid, deadline: (given.append(deadline),
                                                                          real_end_held_group(pgid, deadline))[1])
    code = ("import os, subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', 'import signal, sys, time\\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\\nopen(sys.argv[1], \"w\").close()\\ntime.sleep(60)\\n', "
            "sys.argv[1]])\n"
            "end = time.monotonic() + 30\nwhile not os.path.exists(sys.argv[1]) and time.monotonic() < end:\n"
            "    time.sleep(0.01)\n"
            "open(sys.argv[2], 'w').close()\ntime.sleep(60)\n")
    assert frame.run_command(_python(code, str(member_ready), str(leader_ready)), []) == 128 + signal.SIGTERM, events
    state["stopper"].join(30)
    terms = [sig for sig, _, _ in seen["sent"] if sig == signal.SIGTERM]
    assert (events, terms, given) == (["between", "held"], [signal.SIGTERM], [4.0]), (events, terms, given)


@pytest.mark.parametrize("sender", ["a stop's TERM", "the grace's KILL"])
def test_no_sender_is_inside_its_send_when_the_program_is_marked_ended_or_reaped(tools, handlers, tmp_path,
                                                                                  monkeypatch, sender):
    """Every signal to the program's group is sent under one lock, which the command takes to mark the program ended
    before it reaps it. A sender, from another thread, is held inside its send while the program ends by itself. The
    command must find the lock held when it comes to the mark, must not begin the reap while the sender is inside,
    and nothing is sent once the reap has begun. Verdicts by the order of what happened, none by a time."""
    go, ready = tmp_path / "go", tmp_path / "ready"
    main = threading.main_thread()
    events: list = []
    state = {"inside": False, "reap_began": False}
    come = threading.Event()
    hold = signal.SIGTERM if sender == "a stop's TERM" else signal.SIGKILL
    real_rlock = threading.RLock

    class RecordingLock:
        """The command's lock: asked by the command's own flow while a sender is inside its send, it is first tried
        without waiting, and whether it was held or free is recorded."""

        def __init__(self):
            self.lock = real_rlock()

        def acquire(self, blocking=True, timeout=-1):
            if threading.current_thread() is main and state["inside"]:
                got = self.lock.acquire(blocking=False)
                events.append("free" if got else "held")
                come.set()
                return got or self.lock.acquire()
            return self.lock.acquire(blocking, timeout)

        def release(self):
            self.lock.release()

        def __enter__(self):
            return self.acquire()

        def __exit__(self, *exc):
            self.release()

    def in_wait(seen, when):
        if when == "before":
            if state["inside"]:
                events.append("reap while inside")
            state["reap_began"] = True
            come.set()

    def helper(seen, held):
        end = time.monotonic() + 30
        while not ready.exists() and time.monotonic() < end:  # the program ignores TERM from here on
            time.sleep(0.01)
        held.on_stop("pressure")
        if sender == "the grace's KILL":
            [timer] = seen["timers"]
            timer.function(*timer.args)
    helpers: list = []

    def on_record(seen, held):
        helpers.append(threading.Thread(target=helper, args=(seen, held), daemon=True))
        helpers[-1].start()
    seen = _watched_command(monkeypatch, in_wait=in_wait, on_record=on_record)
    monkeypatch.setattr(frame, "threading", types.SimpleNamespace(**{**vars(frame.threading), "RLock": RecordingLock}))
    spy = os.killpg

    def killpg(pgid, sig):
        if sig == hold and threading.current_thread() is not main and "held inside" not in events:
            events.append("held inside")
            state["inside"] = True
            go.write_text("")  # the program ends by itself
            if not come.wait(30):
                events.append("the command came neither to the lock nor to the reap")
            if state["reap_began"]:
                events.append("not sent: the reap had begun")
            else:
                events.append("sent")
                try:
                    spy(pgid, sig)
                except (ProcessLookupError, PermissionError):
                    pass
            state["inside"] = False
            return None
        return spy(pgid, sig)
    monkeypatch.setattr(frame.os, "killpg", killpg)
    code = ("import os, signal, sys, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nopen(sys.argv[2], 'w').close()\n"
            "end = time.monotonic() + 60\nwhile not os.path.exists(sys.argv[1]) and time.monotonic() < end:\n"
            "    time.sleep(0.01)\n")
    assert frame.run_command(_python(code, str(go), str(ready)), []) == 0, events
    for thread in helpers:
        thread.join(30)
    assert events == ["held inside", "held", "sent"], events
    assert [s for s in seen["sent"] if s[1]] == []


# --- the command line ---------------------------------------------------------------------------------------------------

USAGE = "python -m dodambench.frame run [--worktree PATH]... [--refuse-all] -- COMMAND..."


@pytest.mark.parametrize("argv, message", [
    ([], USAGE), (["go", "--", "x"], USAGE), (["run", "x"], USAGE), (["run", "--"], "no command"),
    (["run", "--bogus", "--", "x"], "unknown option --bogus"), (["run", "--worktree", "--", "x"], "unknown option --worktree"),
])
def test_the_command_line_refuses_what_it_does_not_read_with_its_words(monkeypatch, capsys, argv, message):
    monkeypatch.setattr(frame, "run_command", lambda *a: pytest.fail("the command was run"))
    assert _bounded(lambda: frame.main(argv), 5) == 2
    assert json.loads(capsys.readouterr().err.strip()) == {"refused": True, "reason": "usage", "message": message}


def test_the_command_line_gives_the_command_its_work_trees_and_its_mode_in_any_order(monkeypatch, capsys):
    given = []
    monkeypatch.setattr(frame, "run_command", lambda *a: given.append(a) or 0)
    assert frame.main(["run", "--refuse-all", "--worktree", "/w", "--worktree", "/v", "--", "x", "--worktree"]) == 0
    assert frame.main(["run", "--worktree", "/w", "--", "x"]) == 0
    assert given == [(["x", "--worktree"], ["/w", "/v"], True), (["x"], ["/w"], False)]

    def refusing(*a):
        raise frame.FrameRefused({"refused": True, "reason": "mount", "message": "m"})
    monkeypatch.setattr(frame, "run_command", refusing)
    capsys.readouterr()
    assert frame.main(["run", "--", "x"]) == 2
    assert json.loads(capsys.readouterr().err.strip()) == {"refused": True, "reason": "mount", "message": "m"}

    def failing(*a):
        raise ValueError("boom")
    monkeypatch.setattr(frame, "run_command", failing)
    assert frame.main(["run", "--", "x"]) == 2
    assert json.loads(capsys.readouterr().err.strip()) == {"refused": True, "reason": "frame_fault",
                                                           "message": "ValueError: boom"}


def test_the_frame_run_as_a_module_reads_its_command_line():
    done = subprocess.run([sys.executable, "-m", "dodambench.frame"], cwd=BENCH, capture_output=True, text=True,
                          timeout=60)
    assert done.returncode == 2
    assert json.loads(done.stderr.strip().splitlines()[-1]) == {"refused": True, "reason": "usage", "message": USAGE}


# --- places the second run by machine found unheld ----------------------------------------------------------------------

def test_a_command_of_no_words_is_refused_as_one_that_does_not_begin_with_the_tool():
    assert _said_of([]) == ("command", "a container command begins with the word docker")
    assert _said_of(["podman", "ps"]) == ("command", "a container command begins with the word docker")


def test_a_state_folder_that_is_a_file_of_this_user_closed_to_others_is_refused(tmp_path, monkeypatch):
    place = tmp_path / "closed-file"
    place.write_text("")
    place.chmod(0o600)
    monkeypatch.setattr(frame, "ROOT", place)
    with pytest.raises(frame.FrameRefused) as said:
        frame._safe_root()
    assert (said.value.said["reason"], said.value.said["message"]) == (
        "root_unsafe", f"the frame's state folder {place} is a link, not a folder, not this user's, or open to others")


def test_a_batch_whose_record_cannot_be_read_starts_stops_and_ends_by_what_it_holds_itself(tools):
    held = frame.Batch().open()

    def spoil() -> None:  # a program of the batch, as the same account, writes over the record
        (held.folder / "state.json").write_text("{", encoding="utf-8")
    try:
        spoil()
        done = held.run(["docker", "create", "--name", "a", IMAGE], capture_output=True, text=True)
        assert done.returncode == 0 and len(tools.containers()) == 1
        held.made()
        assert frame._read_state(held.folder) is None  # nothing is written over a record that cannot be read
        assert (held.folder / "state.json").read_text(encoding="utf-8") == "{"
        gone = _dead_pid()
        assert held.record_group(gone) is None
        assert frame._read_state(held.folder) == {"pgid": gone, "child_started": None}
        spoil()
        held.stop("pressure")
        assert held.stopped == "pressure"
        assert tools.containers() == []  # the container named in the batch's own files was removed
        with pytest.raises(frame.FrameStopped) as said:
            held.run(["docker", "create", IMAGE], capture_output=True)
        assert said.value.said == {"refused": True, "reason": "pressure", "message": "memory pressure reached the line"}
        spoil()
    finally:
        held.close()
    assert not held.folder.exists()


def test_a_batch_that_named_nothing_and_whose_record_cannot_be_read_is_collected_without_asking_the_tool(tools,
                                                                                                          tmp_path):
    folder = _run_folder(tmp_path)
    (folder / "state.json").write_text("{", encoding="utf-8")
    tool = _Answering(tmp_path / "tool", {})
    _use(tools, docker=tool.path)
    assert frame.collect(folder, RUN) is True
    assert tool.calls() == []


@pytest.mark.parametrize("answers", [
    {"rm": [1, ""]},            # the containers' removal fails, and the volume's that follows succeeds
    {"silent": ["rm"]},         # the containers' removal does not answer in its time
    {"silent": ["volume rm"]},  # the volume's removal does not answer in its time
])
def test_a_removal_that_fails_or_does_not_answer_leaves_the_batch_not_whole_whatever_follows(tools, tmp_path,
                                                                                               monkeypatch, answers):
    monkeypatch.setitem(frame.SETTINGS, "command_seconds", 1)
    folder = _run_folder(tmp_path, cids=[FIRST], volumes=["v1"])
    tool = _Answering(tmp_path / "tool", {"inspect": {FIRST: RUN}, "volume inspect": {"v1": RUN}, **answers})
    _use(tools, docker=tool.path)
    assert frame.collect(folder, RUN) is False
    assert [c for c in tool.calls() if c[:1] == ["rm"] or c[:2] == ["volume", "rm"]] == [
        ["rm", "--force", "--", FIRST], ["volume", "rm", "--force", "--", "v1"]]


@pytest.mark.parametrize("exists, group, start, sent_signals, said", [
    (True, True, "s", [signal.SIGKILL], False),
    (True, True, "other", [], False),
    (False, True, None, [], True),
    (False, False, None, [], False),
], ids=["confirmed", "another start", "gone, a group there", "gone, no group"])
def test_what_a_dead_batch_left_gets_one_kill_at_its_confirmed_leader_and_nothing_else(tmp_path, monkeypatch, exists,
                                                                                         group, start, sent_signals,
                                                                                         said):
    """A dead batch's program has no parent left: a confirmed leader gets one KILL at once and nothing else (one that
    obeyed TERM would be gone before anything could be confirmed for a KILL). A leader that is gone gets nothing; a
    group with its number is said, not signalled. The folder goes as before."""
    root = tmp_path / "root"
    dead = _record(root, "5" * 32, {"pid": _dead_pid(), "started": "Thu Jan  1 00:00:00 1970", "pgid": GROUP,
                                    "child_started": "s"})
    told = []
    monkeypatch.setattr(frame, "_say", told.append)
    sent = _groups(monkeypatch, exists=exists, group=group, start=start, ends_on=None)
    frame.clean_earlier(root)
    assert sent == [(GROUP, s) for s in sent_signals]
    line = {"group": "a group with the recorded number exists and got no signal", "run": "5" * 32, "pgid": GROUP}
    assert told == ([line] if said else []) + [{"cleaned": "5" * 32}]
    assert not dead.exists()


def test_two_closes_at_once_only_one_gets_past_the_check(tools, monkeypatch):
    """The check, the refusal from the reading and the mark of close are one step under the batch's lock: of two
    closes made at once, one gets past the check and the other returns. The first close is held between its check and
    its mark (in its look at which thread it runs in) until the second has asked for the lock or has got past the
    check itself; the verdict is who got past it."""
    held = frame.Batch().open()
    passed, first_there, second_there, let_go = [], threading.Event(), threading.Event(), threading.Event()
    real_current = threading.current_thread

    def current_thread():
        me = real_current()
        if me.name in ("first", "second"):
            passed.append(me.name)
            if me.name == "first":
                first_there.set()
                let_go.wait(30)
            else:
                second_there.set()
        return me
    monkeypatch.setattr(frame, "threading", types.SimpleNamespace(**{**vars(threading), "current_thread": current_thread}))
    real_entry = held._entry

    class Entry:
        def __enter__(self):
            if real_current().name == "second":
                second_there.set()
            return real_entry.__enter__()

        def __exit__(self, *exc):
            return real_entry.__exit__(*exc)
    held._entry = Entry()
    first = threading.Thread(target=held.close, name="first")
    second = threading.Thread(target=held.close, name="second")
    try:
        first.start()
        assert first_there.wait(30), "the first close did not get past the check"
        second.start()
        assert second_there.wait(30), "the second close neither asked for the lock nor got past the check"
    finally:
        let_go.set()
        first.join(30)
        second.join(30)
    assert passed == ["first"], passed
    assert not first.is_alive() and not second.is_alive()


@pytest.mark.parametrize("said, pgid, named", [
    (None, 2027, None),
    ("   2027    2027 Zs\n   2028    2027 S\n", 2027, [2028]),
    ("75126 75126 Z\n", 75126, []),
    ("\n   2028    2027 S\n\n", 2027, [2028]),
    ("   3000    3001 S\n   2028    2027 S\n", 2027, [2028]),
    ("2028 2027\n", 2027, None),
    ("abc 2027 S\n", 2027, None),
    ("2028 x S\n", 2027, None),
], ids=["unreadable", "the runner's rows", "this computer's zombie alone", "blank lines", "another group",
        "two columns", "a number that is none", "a group that is none"])
def test_what_is_left_of_a_group_is_read_from_the_table_without_its_zombies(monkeypatch, said, pgid, named):
    """The process table's rows as ps printed them on the runner and on this computer: a zombie, by the first letter
    of its state, is not named, nor is another group's member; a blank line is skipped; a table that cannot be read,
    or a row that is not three columns of a number, a number and a state, gives None."""
    asked = []
    monkeypatch.setattr(frame, "_said", lambda tool, args, seconds=None: (asked.append((tool, args)), said)[1])
    assert frame.group_members(pgid) == named
    assert asked == [("ps", ["-A", "-o", "pid=,pgid=,stat="])]


def test_a_record_without_a_start_gets_no_signal_when_the_leaders_start_cannot_be_read(monkeypatch):
    sent = _groups(monkeypatch, exists=True, group=True, start=None, ends_on=signal.SIGTERM)
    assert frame.send_confirmed(GROUP, None, signal.SIGTERM) is False
    assert sent == []


def test_the_one_sending_function_sends_only_to_a_confirmed_leader(monkeypatch):
    sent = _groups(monkeypatch, exists=True, group=True, start="s", ends_on=None, refuses=signal.SIGHUP)
    assert frame.send_confirmed(GROUP, "s", signal.SIGTERM) is True
    assert frame.send_confirmed(GROUP, "other", signal.SIGTERM) is False
    assert frame.send_confirmed(GROUP, None, signal.SIGTERM) is False
    assert frame.send_confirmed(1, "s", signal.SIGTERM) is False
    assert frame.send_confirmed(GROUP, "s", signal.SIGHUP) is False  # refused by the system
    assert sent == [(GROUP, signal.SIGTERM), (GROUP, signal.SIGHUP)]


def test_the_grace_given_for_a_group_holds_in_place_of_the_settings(monkeypatch):
    monkeypatch.setitem(frame.SETTINGS, "end_seconds", 60)
    sent = _groups(monkeypatch, exists=True, group=True, start="s", ends_on=signal.SIGKILL)
    began = time.monotonic()
    frame.end_group(GROUP, "s", grace=0.1)
    assert sent == [(GROUP, signal.SIGTERM), (GROUP, signal.SIGKILL)]
    assert time.monotonic() - began < 10


def test_what_cannot_be_removed_of_earlier_batches_folders_does_not_stop_the_cleaning(tools, tmp_path, capsys):
    root = tmp_path / "root"
    unread = _record(root, "1" * 32, None)
    dead = _record(root, "2" * 32, {"pid": _dead_pid(), "started": "Thu Jan  1 00:00:00 1970"})
    kept = [unread / "kept", dead / "kept"]
    for place in kept:  # a folder whose file cannot be removed by this account
        place.mkdir()
        (place / "file").write_text("")
        place.chmod(0o500)
    _age(unread, 3700)
    capsys.readouterr()
    try:
        frame.clean_earlier(root)
        assert _frame_lines(capsys.readouterr().err) == [{"cleaned": "2" * 32}]
    finally:
        for place in kept:
            if place.exists():
                place.chmod(0o700)


def test_an_opening_refused_after_its_folder_was_made_leaves_no_folder(tools, monkeypatch):
    monkeypatch.setattr(frame, "started_at", lambda pid: None)
    with pytest.raises(frame.FrameRefused) as said:
        frame.Batch().open()
    assert said.value.said["reason"] == "reading_failed"
    assert list((frame.ROOT / "runs").iterdir()) == []


def test_space_is_not_given_back_without_an_answer_of_each_tool_and_a_trim_without_answer_is_said(tools, tmp_path,
                                                                                                   monkeypatch, capsys):
    monkeypatch.setattr(frame, "PLATFORM", "darwin")
    monkeypatch.setitem(frame.SETTINGS, "trim_seconds", 1)
    _use(tools, colima=f"{NOWHERE}/colima")
    frame.give_space_back()
    assert tools.machine_calls() == [] and tools.calls() == []
    _use(tools, docker=f"{NOWHERE}/docker")
    frame.give_space_back()
    assert tools.machine_calls() == [["status"]] and tools.calls() == []
    _use(tools, colima=_program(tmp_path / "colima", "import sys, time\nif sys.argv[1] != 'status':\n    time.sleep(60)\n"))
    capsys.readouterr()
    frame.give_space_back()
    assert tools.calls() == [["ps", "--quiet"]]
    assert _frame_lines(capsys.readouterr().err) == [{"trim": "the container machine's disk was not trimmed"}]


def test_a_question_asked_while_the_process_has_its_batch_goes_through_that_batch(tools, handlers, monkeypatch):
    frame.run(["docker", "create", IMAGE], capture_output=True, check=True)
    held = frame.current()
    assert isinstance(held, frame.Batch)
    monkeypatch.setattr(held, "on_stop", None)  # the process's own batch would interrupt this test's thread
    held.stop("pressure")
    with pytest.raises(frame.FrameStopped) as said:
        frame.run(["docker", "info", "--format", "{{.MemTotal}}"], capture_output=True)
    assert said.value.said == {"refused": True, "reason": "pressure", "message": "memory pressure reached the line"}
    assert [c[0] for c in tools.calls() if c[0] in ("create", "info")] == ["create"]


def test_the_command_on_the_path_of_a_batch_without_a_record_says_there_is_no_batch(tools, tmp_path, capsys):
    folder = tmp_path / "run"
    folder.mkdir()
    capsys.readouterr()
    assert frame.shim(str(folder), "check", ["info", "--format", "{{.MemTotal}}"]) == 2
    assert json.loads(capsys.readouterr().err.strip().splitlines()[-1]) == {
        "refused": True, "reason": "no_batch", "message": "the frame's batch or the container tool is not there"}
    assert tools.calls() == []


def test_a_frame_run_is_joined_and_lends_its_folder_only_by_a_name_of_its_shape_with_a_record_of_its_own(
        tools, monkeypatch):
    me = os.getpid()
    live = {"pid": me, "started": frame.started_at(me)}
    root = frame._safe_root()
    monkeypatch.setattr(frame, "default_root", lambda: root)
    (_record(root, RUN, live) / "tmp").mkdir()
    elsewhere = root / "elsewhere"  # a record of the same process, out of the place of the runs
    (elsewhere / "tmp").mkdir(parents=True)
    (elsewhere / "state.json").write_text(json.dumps(live), encoding="utf-8")
    monkeypatch.setenv("DODAM_FRAME_RUN", RUN)
    joined = frame._outer()
    assert isinstance(joined, frame.Joined) and joined.run_id == RUN
    assert frame._outer_temporary() == [Path(os.path.realpath(root / "runs" / RUN / "tmp"))]
    for name in ("../elsewhere", "b" * 32):  # a name of another shape; a name of its shape without a record
        monkeypatch.setenv("DODAM_FRAME_RUN", name)
        assert frame._outer() is None, name
        assert frame._outer_temporary() == [], name


@pytest.mark.parametrize("missing", ["waitid", "WNOWAIT"])
def test_where_the_interpreter_cannot_wait_without_reaping_the_command_is_refused_before_it_starts(
        tools, handlers, tmp_path, monkeypatch, capsys, missing):
    """Every signal to the program's group is sent under one lock, and only while the program is not reaped. Without
    a way to wait for the program without reaping it, the wait would hold that lock for the program's whole run: a
    stop of the batch, and the KILL after the grace, would reach the program only once it had ended by itself. So
    such an interpreter's command is refused before anything starts, in words that say what is missing."""
    monkeypatch.delattr(frame.os, missing)
    kept = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    ran = tmp_path / "ran"
    capsys.readouterr()
    assert frame.run_command(_python("import sys; open(sys.argv[1], 'w').write('1')", str(ran)), []) == 2
    said = capsys.readouterr().err.strip().splitlines()
    assert [json.loads(line) for line in said] == [{
        "refused": True, "reason": "interpreter",
        "message": f"this Python has no os.{missing}, so it cannot wait for the program without reaping it"}]
    assert not ran.exists()
    assert {sig: signal.getsignal(sig) for sig in kept} == kept
    assert not (frame.ROOT / "runs").exists() or list((frame.ROOT / "runs").iterdir()) == []
    assert tools.calls() == []


IGNORING_CHILD = "import signal, sys, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nopen(sys.argv[1], 'w').write('1')\ntime.sleep(300)\n"
LEAVING_PROGRAM = (
    "import os, subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2] + '.ready'])\n"
    "deadline = time.monotonic() + 30\n"
    "while not os.path.exists(sys.argv[2] + '.ready') and time.monotonic() < deadline:\n"
    "    time.sleep(0.01)\n"
    "open(sys.argv[2], 'w').write(str(child.pid))\n")


def test_what_the_program_leaves_in_its_group_and_does_not_end_when_asked_is_made_to_after_the_grace(
        tools, handlers, tmp_path, monkeypatch):
    monkeypatch.setitem(frame.SETTINGS, "end_seconds", 0.5)
    left = tmp_path / "left"
    assert frame.run_command(_python(LEAVING_PROGRAM, IGNORING_CHILD, str(left)), []) == 0
    pid = int(left.read_text())
    try:
        deadline = time.monotonic() + 10
        while frame._exists(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not frame._exists(pid)
    finally:
        if frame._exists(pid):
            os.kill(pid, signal.SIGKILL)


def test_what_the_program_leaves_is_ended_at_its_end_even_when_the_programs_start_could_not_be_read(
        tools, handlers, tmp_path, monkeypatch):
    monkeypatch.setitem(frame.SETTINGS, "end_seconds", 0.5)
    real_started_at = frame.started_at
    monkeypatch.setattr(frame, "started_at", lambda pid: real_started_at(pid) if pid == os.getpid() else None)
    recorded = []
    real_record_group = frame.Batch.record_group

    def record_group(self, pgid):
        recorded.append(real_record_group(self, pgid))
        return recorded[-1]
    monkeypatch.setattr(frame.Batch, "record_group", record_group)
    left = tmp_path / "left"
    assert frame.run_command(_python(LEAVING_PROGRAM, IGNORING_CHILD, str(left)), []) == 0
    assert recorded == [None]  # the batch's record has no start of the program, so its end cannot confirm the group
    pid = int(left.read_text())
    try:
        deadline = time.monotonic() + 10
        while frame._exists(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not frame._exists(pid)
    finally:
        if frame._exists(pid):
            os.kill(pid, signal.SIGKILL)


def test_a_request_to_end_that_comes_before_the_program_is_known_ends_it_at_once(tools, handlers, monkeypatch):
    monkeypatch.setitem(frame.SETTINGS, "end_seconds", 60)
    command = _python("import time; time.sleep(30)")

    class Asked(subprocess.Popen):
        def __init__(self, args, *rest, **kw):
            if args == command:
                os.kill(os.getpid(), signal.SIGTERM)  # the request comes while the program is being started
            super().__init__(args, *rest, **kw)
    monkeypatch.setattr(frame.subprocess, "Popen", Asked)
    began = time.monotonic()
    assert frame.run_command(command, []) == 143
    assert time.monotonic() - began < 15


def test_a_stop_that_comes_before_the_program_is_known_ends_it_at_once(tools, handlers, monkeypatch, capsys):
    monkeypatch.setattr(frame, "PLATFORM", "darwin")
    monkeypatch.setattr(frame, "free_disk", lambda path: 100 * GIB)
    monkeypatch.setitem(frame.SETTINGS, "every_seconds", 0.05)
    monkeypatch.setitem(frame.SETTINGS, "end_seconds", 60)
    command = _python("import time; time.sleep(30)")
    stopped = threading.Event()
    real_stop = frame.Batch.stop

    def stop(self, reason, read=None):
        real_stop(self, reason, read)
        stopped.set()
    monkeypatch.setattr(frame.Batch, "stop", stop)

    class Late(subprocess.Popen):
        def __init__(self, args, *rest, **kw):
            if args == command:  # the line is crossed, and the batch stops, while the program is being started
                tools.pressure(2)
                assert stopped.wait(30), "the batch did not stop"
            super().__init__(args, *rest, **kw)
    monkeypatch.setattr(frame.subprocess, "Popen", Late)
    capsys.readouterr()
    began = time.monotonic()
    assert frame.run_command(command, []) == 3
    assert time.monotonic() - began < 20
    assert json.loads(capsys.readouterr().err.strip().splitlines()[-1]) == {
        "stopped": "pressure", "message": "memory pressure reached the line"}


def test_a_copy_to_or_from_the_root_is_refused_in_words_that_name_the_root(tools, handlers, tmp_path):
    frame.run(["docker", "create", "--name", "mine", IMAGE], capture_output=True, check=True)
    given = tmp_path / "given"
    given.mkdir()
    words = "the frame does not mount or copy /: only its own temporary folder and the folders named on the call"
    with frame.batch() as held:
        assert _checked_said(held, ["docker", "cp", "mine:/x", "/."], allow=[given]) == ("mount", words)
        assert _checked_said(held, ["docker", "cp", "/.", "mine:/x"], allow=[given]) == ("mount", words)



# --- what the process hands down, and the batch's record -------------------------------------------------------------

def test_a_command_started_while_ended_programs_are_ignored_gives_back_the_code_its_program_ended_with(tools, handlers):
    """A process that ignores SIGCHLD hands that down through exec, and the system then reaps its programs by itself:
    a program that ended with 3 would read as 0, and its number would be free before the mark. The command sets it to
    its default before anything starts."""
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)
    assert frame.run_command(_python("import sys; sys.exit(3)"), []) == 3


def test_the_program_of_a_command_has_none_of_the_three_signals_blocked_whatever_its_caller_blocked(tools, handlers,
                                                                                                  tmp_path):
    """A blocked signal stays blocked through exec: the command's own handlers would never run, and the program would
    hold TERM off until the KILL after the grace. The command unblocks INT, TERM and HUP before anything starts."""
    seen = tmp_path / "mask"
    signal.pthread_sigmask(signal.SIG_BLOCK, (signal.SIGINT, signal.SIGTERM, signal.SIGHUP))
    assert frame.run_command(_python("import signal, sys; open(sys.argv[1], 'w').write(' '.join(str(int(s)) for s in "
                                     "signal.pthread_sigmask(signal.SIG_BLOCK, [])))", str(seen)), []) == 0
    blocked = {int(word) for word in seen.read_text().split()}
    assert blocked & {signal.SIGINT, signal.SIGTERM, signal.SIGHUP} == set(), blocked


def test_a_batch_opened_while_ended_programs_are_ignored_is_refused_before_it_makes_or_takes_anything(
        tools, handlers, tmp_path, monkeypatch):
    """A library does not change its caller's process: where SIGCHLD is ignored a batch is refused, before the frame's
    folder is made, its lock taken or an earlier batch cleaned, since every call of a tool would read as one that
    ended well."""
    root = tmp_path / "root"
    monkeypatch.setattr(frame, "ROOT", root)
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)
    with pytest.raises(frame.FrameRefused) as said:
        frame.Batch().open()
    assert (said.value.said["reason"], said.value.said["message"]) == (
        "children_ignored", "this process ignores SIGCHLD, so the system would reap its programs and a call that failed "
                            "would read as one that ended well; whoever owns the process sets it to its default first")
    assert not root.exists()
    assert tools.calls() == []


def test_the_command_on_the_path_reads_the_codes_of_its_own_calls_whatever_its_process_ignored(tools, handlers,
                                                                                               tmp_path, monkeypatch):
    """The command on the path is a process of the frame's own: in a process that ignores SIGCHLD it sets it to its
    default before its calls, so that a volume the tool does not know reads as one it does not know, and the call
    reaches the tool."""
    monkeypatch.chdir(tmp_path)  # the command on the path starts the tool in the root folder
    execs = []
    monkeypatch.setattr(frame.os, "execve", lambda program, args, env: execs.append(args[1:]))
    with frame.Batch() as held:
        signal.signal(signal.SIGCHLD, signal.SIG_IGN)
        assert frame.shim(str(held.folder), "check", ["volume", "create", "fresh"]) is None
        signal.signal(signal.SIGCHLD, signal.SIG_DFL)
        assert execs == [["volume", "create", "--label", f"{frame.LABEL}={held.run_id}", "fresh"]]


def test_a_stop_still_in_its_collect_when_the_program_becomes_known_ends_it_and_the_command_says_it_stopped(
        tools, handlers, tmp_path, monkeypatch, capsys):
    """A stop is seen from the moment it is asked, not once it is done: a stop that found no program and is still
    collecting when the program's group is recorded has the program asked to end, and the command gives 3 and its
    line while that stop is still held."""
    in_collect, release = threading.Event(), threading.Event()
    real_collect = frame.collect

    def collect(folder, run_id):
        if threading.current_thread().name == "a-stop":
            in_collect.set()
            release.wait(60)
            return True
        return real_collect(folder, run_id)
    monkeypatch.setattr(frame, "collect", collect)
    stoppers = []

    def at_start():
        stopper = threading.Thread(target=seen["batches"][0].stop, args=("pressure",), name="a-stop", daemon=True)
        stoppers.append(stopper)
        stopper.start()
        assert in_collect.wait(30), "the stop did not reach its collect"
    seen = _watched_command(monkeypatch, at_start=at_start)
    ended = tmp_path / "ended"  # written only by a program that was not asked to end: past it, the test fails
    try:
        code = frame.run_command(_python("import sys, time; time.sleep(20); open(sys.argv[1], 'w').write('1')",
                                         str(ended)), [])
        said = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.startswith('{"stopped"')]
        held_still = stoppers[0].is_alive()
    finally:
        release.set()
        for stopper in stoppers:
            stopper.join(30)
    assert (code, ended.exists(), held_still) == (3, False, True)
    assert said == [{"stopped": "pressure", "message": "memory pressure reached the line"}]


def _hold_record(folder: Path) -> int:
    """The record's lock held from outside, as a frozen command on the path would hold it."""
    fd = os.open(folder / "state.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def test_while_another_holds_the_record_past_its_bound_a_start_is_refused_and_a_stop_goes_on(tools, tmp_path,
                                                                                            monkeypatch, capsys):
    """Every change of the batch's record waits for its lock within a bound. Past it a start is refused, by code and on
    the path, and the record keeps "made" false; once "made" is written a start takes no lock. A stop says that its
    record was not written and goes on: its programs are asked to end and its containers collected."""
    monkeypatch.chdir(tmp_path)  # the command on the path starts the tool in the root folder
    monkeypatch.setitem(frame.SETTINGS, "record_lock_seconds", 0.2)
    # The bound is read on a clock of the test's own that only the frame's pauses move: three changes meet the held
    # lock, each pausing at most 21 times of 0.01 seconds before its bound, and a wait past that fails here.
    clock, pauses = [0.0], []

    def pause(seconds):
        pauses.append(seconds)
        assert len(pauses) <= 100, "a change of the record waited past the bound of its lock"
        clock[0] += seconds
    monkeypatch.setattr(frame, "_clock", lambda: clock[0])
    monkeypatch.setattr(frame, "_pause", pause)
    execs = []
    monkeypatch.setattr(frame.os, "execve", lambda program, args, env: execs.append(args[1:]))
    stops = []
    with frame.Batch(on_stop=stops.append) as held:
        holder = _hold_record(held.folder)
        try:
            with pytest.raises(frame.FrameRefused) as said:
                held.run(["docker", "create", "--name", "a", IMAGE], capture_output=True)
            assert (said.value.said["reason"], said.value.said["message"]) == (
                "frame_fault", "the frame could not keep its record of the command: the batch's record was held by "
                               "another past 0.2 seconds")
            capsys.readouterr()
            assert frame.shim(str(held.folder), "check", ["create", *CAPS, IMAGE]) == 2
            assert json.loads(capsys.readouterr().err.strip().splitlines()[-1]) == {
                "refused": True, "reason": "frame_fault",
                "message": "TimeoutError: the batch's record was held by another past 0.2 seconds"}
            assert execs == [] and tools.containers() == [] and frame._read_state(held.folder)["made"] is False
        finally:
            os.close(holder)
        assert held.run(["docker", "create", "--name", "a", IMAGE], capture_output=True).returncode == 0
        holder = _hold_record(held.folder)
        try:
            assert held.run(["docker", "create", "--name", "b", IMAGE], capture_output=True).returncode == 0
            capsys.readouterr()
            held.stop("pressure")
            assert (stops, held.stopped, tools.containers()) == (["pressure"], "pressure", [])
            assert "stopped" not in frame._read_state(held.folder)
            assert _frame_lines(capsys.readouterr().err)[0] == {
                "record": "TimeoutError: the batch's record was held by another past 0.2 seconds", "run": held.run_id}
        finally:
            os.close(holder)


def test_two_changes_of_the_record_at_once_are_both_kept(tools, monkeypatch):
    """A change of the record held between its read and its write, and a stop meanwhile in another thread: the stop
    waits for the record's lock, and the record ends with both."""
    gone = _dead_pid()
    with frame.Batch() as held:
        first_in, first_go, waiting = threading.Event(), threading.Event(), threading.Event()
        real_write, real_pause = frame._write_state, frame._pause

        def write(folder, state):
            if threading.current_thread().name == "first" and not first_in.is_set():
                first_in.set()
                first_go.wait(30)
            real_write(folder, state)
        monkeypatch.setattr(frame, "_write_state", write)
        monkeypatch.setattr(frame, "_pause", lambda seconds: (waiting.set(), real_pause(seconds)))
        first = threading.Thread(target=held.record_group, args=(gone,), name="first")
        first.start()
        assert first_in.wait(30), "the first change did not reach its write"
        second = threading.Thread(target=held.stop, args=("pressure",), name="second")
        second.start()
        deadline = time.monotonic() + 30
        while not waiting.is_set() and second.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        first_go.set()
        first.join(30)
        second.join(30)
        state = frame._read_state(held.folder)
        assert (state.get("pgid"), state.get("stopped")) == (gone, "pressure"), state


def test_a_command_whose_record_of_the_group_cannot_be_written_still_ends_and_reaps_its_program(tools, handlers,
                                                                                                monkeypatch):
    """Where the record of the program's group cannot be written, that is said, and the program is waited for, reaped
    and its code given back all the same."""
    real_write = frame._write_state

    def write(folder, state):
        if "pgid" in state:
            raise OSError(28, "No space left on device")
        real_write(folder, state)
    monkeypatch.setattr(frame, "_write_state", write)
    told: list = []
    monkeypatch.setattr(frame, "_say", told.append)
    seen = _watched_command(monkeypatch)
    assert frame.run_command(_python("import sys; sys.exit(3)"), []) == 3
    assert seen["reaped"]
    assert told == [{"record": "OSError: [Errno 28] No space left on device", "run": seen["batches"][0].run_id}]


def test_a_stop_whose_record_cannot_be_written_still_tells_and_collects(tools, monkeypatch):
    """A stop whose record cannot be written says so and goes on: whoever runs the batch is told, its containers are
    collected and the stop is done."""
    stops, told = [], []
    with frame.Batch(on_stop=stops.append) as held:
        assert held.run(["docker", "create", "--name", "a", IMAGE], capture_output=True).returncode == 0

        def write(folder, state):
            raise OSError(28, "No space left on device")
        monkeypatch.setattr(frame, "_write_state", write)
        monkeypatch.setattr(frame, "_say", told.append)
        held.stop("pressure")
        assert (stops, held.stopped, tools.containers()) == (["pressure"], "pressure", [])
        assert told[0] == {"record": "OSError: [Errno 28] No space left on device", "run": held.run_id}


@pytest.mark.parametrize("case", ["the write fails", "the lock is held past its bound"])
def test_a_group_that_cannot_be_taken_out_of_the_record_is_said_and_the_program_is_reaped_all_the_same(
        tools, handlers, monkeypatch, case):
    monkeypatch.setitem(frame.SETTINGS, "record_lock_seconds", 0.2)
    told: list = []
    monkeypatch.setattr(frame, "_say", told.append)
    holders = []

    def on_record(seen, held):
        if case == "the write fails":
            def write(folder, state):
                raise OSError(28, "No space left on device")
            monkeypatch.setattr(frame, "_write_state", write)
        else:
            holders.append(_hold_record(held.folder))
    seen = _watched_command(monkeypatch, on_record=on_record)
    try:
        assert frame.run_command(_python("import sys; sys.exit(3)"), []) == 3
    finally:
        for fd in holders:
            os.close(fd)
    assert seen["reaped"]
    words = ("OSError: [Errno 28] No space left on device" if case == "the write fails"
             else "TimeoutError: the batch's record was held by another past 0.2 seconds")
    assert told == [{"record": words, "run": seen["batches"][0].run_id}]


def test_a_record_lock_that_is_a_link_refuses_the_start_and_makes_nothing_where_it_points(tools, tmp_path):
    with frame.Batch() as held:
        pointed = tmp_path / "pointed-at"
        (held.folder / "state.lock").symlink_to(pointed)
        with pytest.raises(frame.FrameRefused) as said:
            held.run(["docker", "create", "--name", "a", IMAGE], capture_output=True)
        assert said.value.said["reason"] == "frame_fault"
        assert not pointed.exists() and not pointed.is_symlink() and tools.containers() == []


def test_a_stop_of_a_batch_whose_folder_is_gone_says_nothing_of_its_record(tools, monkeypatch):
    stops, told = [], []
    held = frame.Batch(on_stop=stops.append).open()
    try:
        shutil.rmtree(held.folder)
        monkeypatch.setattr(frame, "_say", told.append)
        held.stop("pressure")
        assert (stops, held.stopped) == (["pressure"], "pressure")
        assert [line for line in told if "record" in line] == []
    finally:
        held.close()


@pytest.mark.parametrize("case", ["the write fails", "the lock is held past its bound"])
def test_a_note_of_a_container_made_by_another_way_that_cannot_be_written_raises_and_notes_nothing(tools, monkeypatch,
                                                                                                  case):
    monkeypatch.setitem(frame.SETTINGS, "record_lock_seconds", 0.2)
    failing = {"on": False}
    real_write = frame._write_state

    def write(folder, state):
        if failing["on"]:
            raise OSError(28, "No space left on device")
        real_write(folder, state)
    monkeypatch.setattr(frame, "_write_state", write)
    with frame.Batch() as held:
        holder = None
        if case == "the write fails":
            failing["on"] = True
        else:
            holder = _hold_record(held.folder)
        try:
            with pytest.raises(OSError):
                held.made()
        finally:
            failing["on"] = False
            if holder is not None:
                os.close(holder)
        assert frame._read_state(held.folder)["made"] is False


def test_a_signal_by_the_record_reaches_the_group_whose_leader_it_confirms(tools):
    with frame.Batch() as held:
        leader = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
        try:
            assert held.record_group(leader.pid) is not None
            assert held.signal_recorded(signal.SIGTERM) is True
            assert leader.wait(30) == -signal.SIGTERM
        finally:
            if leader.poll() is None:
                leader.kill()
                leader.wait()
            held.forget_group()


def test_an_opening_refused_before_its_folder_is_named_removes_nothing(tools, tmp_path, monkeypatch):
    here = tmp_path / "here"
    here.mkdir()
    (here / "kept").write_text("1")
    monkeypatch.chdir(here)

    def refusing(root):
        raise frame._refuse("lock_held", "a refusal before the batch's folder is named")
    monkeypatch.setattr(frame, "clean_earlier", refusing)
    with pytest.raises(frame.FrameRefused):
        frame.Batch().open()
    assert sorted(p.name for p in here.iterdir()) == ["kept"]


def test_a_group_noted_by_a_batch_whose_folder_is_gone_is_given_no_start(tools):
    """A batch whose folder is gone has no record: the group it is asked to note is not noted, and no start of it is
    given back, so that whoever started the program knows that no stop of the batch can reach it."""
    leader = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    held = frame.Batch().open()
    try:
        shutil.rmtree(held.folder)
        assert frame.started_at(leader.pid) is not None
        assert held.record_group(leader.pid) is None
    finally:
        held.close()
        leader.kill()
        leader.wait()


def test_a_group_taken_out_of_the_record_leaves_every_other_key_as_it_was(tools):
    """Taking the program's group out of the record takes its two keys and nothing else: what the batch noted, such as
    a container made by another way, stays for its close."""
    leader = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        with frame.Batch() as held:
            held.made()
            assert held.record_group(leader.pid) is not None
            before = frame._read_state(held.folder)
            held.forget_group()
            after = frame._read_state(held.folder)
    finally:
        leader.kill()
        leader.wait()
    assert {"made", "pgid", "child_started"} <= set(before) and before["made"] is True
    assert after == {key: value for key, value in before.items() if key not in ("pgid", "child_started")}

"""The frame, held by kind after the second look.

One closed table: it holds the starts the repository makes, counted, and nothing more; what only code may pass, the
command on the path refuses; every object a command names, a volume included, is asked of the tool for the batch's
mark, and a volume whose name is already taken is not made again. One place enforces: the command on the path starts
nothing for a batch whose process is gone, and no refusal ends in a traceback. Nothing from the caller's environment:
the tool is started with an environment built from fixed parts, and the pilot's and the Gemini job's own calls reach
it the same way. The edges: what cannot be read is never taken as alive; a group gets a signal only when it is
confirmed as the batch's, and the programs of a dead run are ended when their group outlives its leader; space is
given back whenever the batch made a container; a signal that comes before the program is known still ends it; the
attack run's agy gets the batch's temporary folder. These tests give the frame its tools as stand-ins through a
parameter of the code, never through the path."""
from __future__ import annotations

import importlib.util
import json
import os
import pwd
import shutil
import signal
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from dodambench import frame
from test_frame_table import refused, tools  # noqa: F401 - the fixture of the frame's stand-ins

REPO = Path(__file__).resolve().parents[2]
IMAGE = "dodam-bench/python:dev"
ACCOUNT_HOME = pwd.getpwuid(os.getuid()).pw_dir
# the path the tool is started with, written out for each platform
FIXED_PATH = {"darwin": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
              "linux": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"}


def _dead_pid() -> int:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def _shim_said(done: subprocess.CompletedProcess) -> dict:
    """What the command on the path said when it refused: one line of JSON, and no traceback."""
    assert "Traceback" not in done.stderr, done.stderr
    return json.loads(done.stderr)


def _record(root: Path, run: str, state: dict) -> Path:
    folder = root / "runs" / run
    (folder / "cids").mkdir(parents=True)
    root.chmod(0o700)
    (folder / "state.json").write_text(json.dumps({"run": run, **state}))
    return folder


# --- one closed table: the counted uses and nothing more ---------------------------------------------------------------

@pytest.mark.parametrize("words, reason", [
    # no start of the repository stops a container or lists them: removing stops it
    (["docker", "stop", "mine"], "command"),
    (["docker", "ps", "--all", "--quiet"], "command"),
    # the one label a start names is the Gemini job's run label, sixteen hexadecimal digits
    (["docker", "run", "--label", "other=1", IMAGE], "value"),
    (["docker", "run", "--label", "dodam-gemini-run=ab12", IMAGE], "value"),
    # the one entry point a start names
    (["docker", "run", "--entrypoint", "/bin/sh", IMAGE], "value"),
    # the images of the seven languages, as the repository builds them
    (["docker", "run", "alpine"], "value"),
    (["docker", "run", "dodam-bench/python:latest"], "value"),
    (["docker", "run", "dodam-bench/../python:dev"], "value"),
    # processors as a whole number, as a task's limits give them
    (["docker", "run", "--cpus", "1.5", IMAGE], "value"),
    # the forms no start uses: the long form of -e, the short form of --volume, a type on inspect
    (["docker", "run", "--env", "A=1", IMAGE], "option"),
    (["docker", "run", "-v", "asked:/x", IMAGE], "option"),
    (["docker", "inspect", "--type", "container", "--format", "{{.Id}}", "mine"], "option"),
    # removing is written out: --force, never -f
    (["docker", "rm", "-f", "mine"], "option"),
    (["docker", "volume", "rm", "-f", "asked"], "option"),
    # the memory-backed folders are the two a start gives: the cases' folder and the judge tests' strict one
    (["docker", "run", "--tmpfs", "/x", IMAGE], "value"),
    (["docker", "run", "--tmpfs", "/dodam-cases:rw,exec,suid,dev,size=8m,mode=0711", IMAGE], "value"),
    (["docker", "run", "--tmpfs", "/dodam-cases:rw,exec,nosuid,nodev,size=8m,nr_inodes=20000,mode=0777", IMAGE],
     "value"),
    # caps of the shapes the tasks give: none is zero, none beyond what a machine has
    (["docker", "run", "--memory", "0m", IMAGE], "value"),
    (["docker", "run", "--memory", "100000m", IMAGE], "value"),
    (["docker", "run", "--memory-swap", "65g", IMAGE], "value"),
    (["docker", "run", "--cpus", "0", IMAGE], "value"),
    (["docker", "run", "--cpus", "100", IMAGE], "value"),
    (["docker", "run", "--pids-limit", "0", IMAGE], "value"),
    (["docker", "run", "--pids-limit", "1000000", IMAGE], "value"),
    # what is named once: the run's label, the judge tests' own options
    (["docker", "run", "--label", "dodam-gemini-run=0123456789abcdef", "--label", "dodam-gemini-run=fedcba9876543210",
      IMAGE], "option"),
    (["docker", "run", "--cap-add", "LINUX_IMMUTABLE", "--cap-add", "LINUX_IMMUTABLE", IMAGE], "option"),
])
def test_what_no_start_of_the_repository_uses_is_not_in_the_table(tools, words, reason):
    frame.run(["docker", "create", "--name", "mine", IMAGE], capture_output=True, check=True)
    frame.run(["docker", "volume", "create", "asked"], capture_output=True, check=True)
    before = len(tools.calls())
    assert refused(words) == reason, words
    assert len(tools.calls()) == before, "a refused command reached the container tool"


@pytest.mark.parametrize("words", [
    ["docker", "create", "--security-opt", "seccomp=unconfined", IMAGE],
    ["docker", "create", "--cap-add", "LINUX_IMMUTABLE", IMAGE],
])
def test_what_only_code_may_pass_the_command_on_the_path_refuses(tools, words):
    assert refused(words) is None, "code may pass it: the judge's tests do"
    frame.close()
    with frame.Batch(shim=True) as held:
        env = {**os.environ, **held.env()}
        done = subprocess.run(words, env=env, capture_output=True, text=True)
        assert done.returncode == 2 and _shim_said(done)["reason"] == "option", done.stderr
    assert len([c for c in tools.calls() if c[:1] == ["create"]]) == 1


def test_a_volume_named_on_a_start_is_asked_for_the_batchs_mark(tools):
    tools.add_volume("given", {})  # someone else's
    with frame.Batch() as held:
        (held.folder / "volumes" / "given").write_text("")  # no file stands in for asking
        with pytest.raises(frame.FrameRefused) as said:
            held.run(["docker", "run", "--rm", "--volume", "given:/x", IMAGE], capture_output=True)
        assert said.value.said["reason"] in ("mount", "not_own"), said.value.said
    assert not [c for c in tools.calls() if c[:1] == ["run"]]
    assert any(c[:2] == ["volume", "inspect"] for c in tools.calls()), "the volume's mark was not asked"


def test_a_volume_whose_name_is_taken_is_not_made_again(tools):
    tools.add_volume("given", {})
    assert refused(["docker", "volume", "create", "given"]) == "not_own"
    assert not [c for c in tools.calls() if c[:2] == ["volume", "create"]]
    assert refused(["docker", "run", "--rm", "--volume", "given:/x", IMAGE]) in ("mount", "not_own")


# --- one place enforces --------------------------------------------------------------------------------------------------

def test_the_command_on_the_path_starts_nothing_for_a_batch_whose_process_is_gone(tools):
    with frame.Batch(shim=True) as held:
        env = {**os.environ, **held.env()}
        state = json.loads((held.folder / "state.json").read_text())
        (held.folder / "state.json").write_text(json.dumps({**state, "pid": _dead_pid()}))
        done = subprocess.run(["docker", "create", IMAGE], env=env, capture_output=True, text=True)
        assert done.returncode == 2 and _shim_said(done)["reason"] == "no_batch", done.stderr
        (held.folder / "state.json").write_text(json.dumps(state))
    assert not [c for c in tools.calls() if c[:1] == ["create"]]


def test_no_refusal_ends_in_a_traceback(tools):
    with frame.Batch(shim=True) as held:
        env = {**os.environ, **held.env()}
        shutil.rmtree(held.folder / "volumes")  # what the frame writes cannot be written
        done = subprocess.run(["docker", "volume", "create", "asked"], env=env, capture_output=True, text=True)
        assert done.returncode == 2 and _shim_said(done)["refused"] is True, done.stderr
        with pytest.raises(frame.FrameRefused):
            held.run(["docker", "volume", "create", "asked"], capture_output=True)
        (held.folder / "volumes").mkdir()


# --- nothing from the caller's environment ------------------------------------------------------------------------------

def test_the_tool_is_started_with_an_environment_built_from_fixed_parts(tools, tmp_path, monkeypatch):
    for name, value in {"HOME": str(tmp_path / "elsewhere"), "LD_PRELOAD": "/tmp/x.so", "SSL_CERT_FILE": "/tmp/x.pem",
                        "XDG_CONFIG_HOME": str(tmp_path / "config"), "DOCKER_HOST": "tcp://elsewhere:2375"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("PATH", f"{tmp_path / 'first'}{os.pathsep}{os.environ['PATH']}")
    frame.run(["docker", "info", "--format", "{{.MemTotal}}"], capture_output=True, check=True)
    frame.run(["docker", "create", IMAGE], capture_output=True, check=True)
    seen = tools.whole_envs()
    assert len(seen) >= 2
    for env in seen:
        # the stand-in's own Python adds LC_CTYPE when no locale is set (PEP 538), and macOS gives every process its
        # text encoding; nothing else is there but what the frame gave
        env.pop("LC_CTYPE", None)
        env.pop("__CF_USER_TEXT_ENCODING", None)
        assert env == {"HOME": ACCOUNT_HOME, "PATH": FIXED_PATH[frame.PLATFORM],
                       "LC_ALL": "C", "TZ": "UTC0", "DOCKER_CONFIG": frame.tool_config(), "DOCKER_HOST": frame.daemon_address()}, env


def test_the_pilots_own_calls_reach_the_tool_by_its_fixed_path_with_the_built_environment(tools, tmp_path, monkeypatch):
    from dodambench import pilot
    lie = tmp_path / "lie"
    lie.mkdir()
    (lie / "docker").write_text(f"#!/bin/sh\ntouch {tmp_path / 'the-lie-ran'}\nexit 0\n")
    (lie / "docker").chmod(0o755)
    monkeypatch.setenv("PATH", f"{lie}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("DOCKER_HOST", "tcp://elsewhere:2375")
    pilot.image_present(IMAGE)
    pilot.DockerContainers().remove("web-signup__python__abc__")
    assert not (tmp_path / "the-lie-ran").exists(), "the pilot reached a container tool by the path"
    asked = tools.calls()
    assert asked[:1] == [["image", "inspect", IMAGE]], asked
    own = {"DOCKER_CONFIG": frame.tool_config(), "DOCKER_HOST": frame.daemon_address()}
    assert all(env == own for env in tools.envs()), tools.envs()


def test_a_record_without_a_start_time_is_not_alive_while_its_number_is_in_use(tools):
    other = subprocess.Popen(["sleep", "30"])  # a process that is not the run's, holding the number the record names
    try:
        run = "d" * 32
        folder = _record(frame.ROOT, run, {"pid": other.pid, "started": None, "made": True})
        tools.add_container("c" * 64, {"dodam.frame.run": run})
        (folder / "cids" / "x").write_text("c" * 64)
        frame.Batch().open().close()
        assert tools.containers() == [] and not folder.exists(), "a record whose start was never read was kept"
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_a_batch_whose_own_start_cannot_be_read_does_not_open(tools, tmp_path):
    silent = tmp_path / "ps"
    silent.write_text("#!/bin/sh\nexit 1\n")
    silent.chmod(0o755)
    before = frame.use_tools(**tools.tools(), ps=str(silent))
    try:
        held = None
        with pytest.raises(frame.FrameRefused) as said:
            held = frame.Batch().open()
        assert said.value.said["reason"] == "reading_failed", said.value.said
    finally:
        if held is not None:
            held.close()
        frame.use_tools(**before)


def test_the_programs_of_a_dead_run_whose_leader_is_gone_get_no_signal_and_a_line_says_their_group_exists(
        tools, monkeypatch, capsys):
    """A dead run whose recorded leader is gone: nothing confirms that its number is still the run's, so nothing is
    sent to it, and one line says that a group with that number exists. What the leader left behind runs on. A probe
    with signal 0 is not counted as sent: the frame asks after a number with it, and the stand-in passes it on
    unrecorded. (A dead
    run's program that still runs, with its start as recorded, gets one KILL: test_frame.py's
    test_what_a_run_that_was_killed_left_is_ended_and_removed_by_the_next_batch.)"""
    # The member must outlive the close for the last assertion: a close that took longer than its 30 seconds fails
    # the test, and never passes it.
    group = subprocess.Popen(["sh", "-c", "sleep 30 & echo $!; exit 0"], start_new_session=True,
                             stdout=subprocess.PIPE, text=True)
    member = int(group.stdout.readline())
    group.wait()  # the leader is gone; the program it left holds the group
    group.stdout.close()
    pgid = group.pid
    sent = []
    real_killpg, real_kill = os.killpg, os.kill

    def killpg(number, sig):
        if sig:
            sent.append(("killpg", number, sig))
        return real_killpg(number, sig)

    def kill(number, sig):
        if sig:
            sent.append(("kill", number, sig))
        return real_kill(number, sig)
    try:
        _record(frame.ROOT, "e" * 32, {"pid": _dead_pid(), "started": "x", "pgid": pgid, "child_started": "y"})
        capsys.readouterr()
        with monkeypatch.context() as spying:
            spying.setattr(frame.os, "killpg", killpg)
            spying.setattr(frame.os, "kill", kill)
            frame.Batch().open().close()
        said = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.startswith("{")]
        assert [s for s in sent if s[1] in (pgid, -pgid, member)] == [], sent
        assert said.count({"frame": {"group": "a group with the recorded number exists and got no signal",
                                     "run": "e" * 32, "pgid": pgid}}) == 1, said
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(member)], capture_output=True, text=True).stdout.strip()
        assert state and not state.startswith("Z"), f"the member's state is {state!r}"
    finally:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def test_a_group_the_run_started_itself_gets_no_signal_once_its_leader_is_another_process(tools):
    other = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        with frame.Batch() as held:
            state = json.loads((held.folder / "state.json").read_text())
            # the group of the run's own program, recorded as the run's own; that program has ended and its number
            # has gone to another program since
            state.update(pgid=other.pid, child_started="Thu Jan  1 00:00:00 1970", own_group=True)
            (held.folder / "state.json").write_text(json.dumps(state))
        assert other.poll() is None, "a group whose leader is not the run's program was sent a signal"
    finally:
        other.kill()
        other.wait()


def test_space_is_given_back_when_the_batch_made_a_container_whatever_its_files_hold(tools, monkeypatch):
    monkeypatch.setattr(frame, "PLATFORM", "darwin")
    monkeypatch.setattr(frame, "free_disk", lambda path: 100 * 2**30)
    monkeypatch.setitem(frame.SETTINGS, "every_seconds", 3600)
    with frame.Batch() as held:
        held.run(["docker", "create", IMAGE], capture_output=True, check=True)
        for kept in (held.folder / "cids").glob("*"):
            kept.unlink()  # as if the container had been made before its id reached its file
    assert ["ssh", "--", "sudo", "fstrim", "-a"] in tools.machine_calls(), tools.machine_calls()


def test_a_signal_before_the_program_is_known_still_ends_it(tools, monkeypatch):
    real = subprocess.Popen
    mark = "the-program-of-this-test"

    class Popen(real):
        def __init__(self, args, *more, **kwargs):
            super().__init__(args, *more, **kwargs)
            if isinstance(args, list) and mark in args:
                os.kill(os.getpid(), signal.SIGTERM)  # before the frame has the program in hand

    kept = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    monkeypatch.setattr(subprocess, "Popen", Popen)
    try:
        began = time.monotonic()
        code = frame.run_command([sys.executable, "-c", "import time; time.sleep(20)", mark], [])
        took = time.monotonic() - began
    finally:
        for sig, handler in kept.items():
            signal.signal(sig, handler)
    assert took < 15, f"the program ran {took:.0f} seconds after the signal"
    assert code == 128 + signal.SIGTERM


def test_the_attack_template_asks_only_for_what_the_table_passes():
    """What the template tells agy to do with containers is what the frame passes: removing, never stopping."""
    text = (REPO / "tools/gemini/templates/attack.md").read_text(encoding="utf-8").lower()
    assert "remove every container you started with `docker rm --force`" in text
    assert "stop and remove" not in text and "docker stop" not in text


def _job():
    name = "dodam_gemini_job_for_frame"
    spec = importlib.util.spec_from_file_location(name, REPO / "tools/gemini/job.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # its dataclasses look their module up by name
    spec.loader.exec_module(module)
    return module


def test_the_attack_runs_agy_gets_the_batchs_temporary_folder(tools, tmp_path):
    job = _job()
    repo = tmp_path / "checkout"
    repo.mkdir()
    settings = types.SimpleNamespace(frame_root=str(frame.ROOT), frame_tools=tools.tools())
    with job.attack_batch("attack", {"PATH": os.environ["PATH"]}, repo, settings) as env:
        given = frame.ROOT / "runs" / env["DODAM_FRAME_RUN"] / "tmp"
        assert env.get("TMPDIR") == str(given), env


# --- the run by machine: the rule finds the breaks, nobody picks them -----------------------------------------------------

def _breaks():
    spec = importlib.util.spec_from_file_location("frame_breaks", REPO / "bench/experiments/frame_breaks.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.breaks()


@pytest.mark.parametrize("file, function, kind, text", [
    # the condition the first look took out unseen: a container is the run's when the tool says it carries the mark
    ("bench/dodambench/frame.py", "collect", "condition made false", "_label_of(ident) == run_id"),
    ("bench/dodambench/frame.py", "collect", "condition made true", "_label_of(ident) == run_id"),
    # whether a process lives is a returned condition, not an if
    ("bench/dodambench/frame.py", "_alive", "condition made true", "started_at(pid) == recorded"),
    # one part of a condition of several: the state folder is a link, or not a folder, or another's, or open
    ("bench/dodambench/frame.py", "_safe_root", "operand taken out", "stat.S_ISLNK(info.st_mode)"),
    # a refusal raised
    ("bench/dodambench/frame.py", "_memory", "refusal taken out", "_refuse("),
    # a refusal returned by the command on the path
    ("bench/dodambench/frame.py", "shim", "refusal taken out", "_shim_refuse("),
    # what the command on the path is told it is, passed as a keyword
    ("bench/dodambench/frame.py", "shim", "keyword turned round", "code=False"),
    # one name of a closed list, and the shape of a value
    ("bench/dodambench/frame.py", "<module>", "element taken out", '".ssh"'),
    ("bench/dodambench/frame.py", "<module>", "shape made a wildcard", "dodam-bench/(?:python"),
    # the environment the tool is started with, passed as an argument
    ("bench/dodambench/pilot.py", "_docker", "environment taken out", "env=frame.tool_env()"),
    # the pilot opens its batch, and the Gemini job holds one around agy
    ("bench/dodambench/pilot.py", "run_one", "holding statement taken out", "frame.batch("),
    ("tools/gemini/job.py", "attack_batch", "holding statement taken out", "frame.batch("),
    ("tools/gemini/job.py", "_job", "batch made empty", "attack_batch("),
])
def test_the_breaking_rule_finds_the_places_written_here(file, function, kind, text):
    found = [b for b in _breaks() if b["file"] == file and b["function"] == function and b["kind"] == kind
             and text in b["find"]]
    assert found, f"no break of {kind} at {text} in {function} of {file}"


def test_every_break_names_one_place_and_changes_it():
    found = _breaks()
    assert len(found) > 100, len(found)
    places = [(b["file"], b["line"], b["kind"], b["find"], b["put"]) for b in found]
    assert len(places) == len(set(places)), "a place is broken twice"
    assert all(b["find"] != b["put"] for b in found)


def _rule():
    spec = importlib.util.spec_from_file_location("frame_breaks_rule", REPO / "bench/experiments/frame_breaks.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


NOTHING_FAILED = "a refusing stand-in was reached where no test named it (the end of the run)\n413 passed in 119.16s"


@pytest.mark.parametrize("code, out, verdict", [
    (0, "413 passed in 119.16s", "SURVIVES"),
    (1, "FAILED tests/test_frame.py::test_a - AssertionError\n1 failed, 12 passed in 1.00s", "caught"),
    (1, "ERROR tests/test_frame.py::test_a - OSError\n1 error in 1.00s", "caught"),
    (1, NOTHING_FAILED, "ended with 1, no test failed"),
    (None, "........", "caught: the tests did not end in their time"),
    (3, "INTERNALERROR> KeyError: 'linux'", "the check itself failed"),
], ids=["all passed", "a failed test", "an error", "ended with 1 and nothing failed", "not ended", "internal error"])
def test_only_a_failed_test_or_an_error_catches_a_break(code, out, verdict):
    """A tests' process that ended with 1 and named no failed test and no error was not failed by a test (the suite's
    guard fails the run at its end, for one): it gets a verdict of its own, counted as not caught, and its whole
    output is kept, so that the lines that say why are in the log."""
    rule = _rule()
    assert rule.verdict_of(code, out) == verdict
    kept = rule.kept_output(verdict, out)
    if verdict == "caught":
        assert kept == "\n".join(line for line in out.splitlines() if line.startswith(("FAILED", "ERROR"))) + \
            "\n" + out.splitlines()[-1]
    else:
        assert kept == out


# --- every start without network; the command on the path caps every start ---------------------------------------------

def test_every_start_the_frame_writes_has_no_network(tools):
    frame.run(["docker", "create", "--name", "plain", IMAGE], capture_output=True, check=True)
    frame.run(["docker", "run", "--rm", "--network", "none", IMAGE], capture_output=True, check=True)
    starts = [c for c in tools.calls() if c[:1] in (["create"], ["run"])]
    assert len(starts) == 2, starts
    for call in starts:
        assert call.count("--network") == 1 and call[call.index("--network") + 1] == "none", call
        assert call.index("--network") < call.index(IMAGE), call
    assert refused(["docker", "run", "--network", "bridge", IMAGE]) == "value"


CAPS = ["--memory", "256m", "--memory-swap", "256m", "--pids-limit", "64"]


@pytest.mark.parametrize("words, reason", [
    (["docker", "create", IMAGE], "option"),
    (["docker", "create", "--memory", "256m", "--pids-limit", "64", IMAGE], "option"),
    (["docker", "create", "--memory", "256m", "--memory-swap", "512m", "--pids-limit", "64", IMAGE], "value"),
    (["docker", "create", "--memory", "256m", "--memory-swap", "256m", "--pids-limit", "100000", IMAGE], "value"),
    (["docker", "create", *CAPS, "--tmpfs", "/strict:strictatime", IMAGE], "option"),
])
def test_the_command_on_the_path_caps_every_start(tools, words, reason):
    frame.close()
    with frame.Batch(shim=True) as held:
        env = {**os.environ, **held.env()}
        done = subprocess.run(words, env=env, capture_output=True, text=True)
        assert done.returncode == 2 and _shim_said(done)["reason"] == reason, done.stderr
        made = subprocess.run(["docker", "create", *CAPS, IMAGE], env=env, capture_output=True, text=True)
        assert made.returncode == 0, made.stderr
    assert len([c for c in tools.calls() if c[:1] == ["create"]]) == 1


def test_code_gives_the_strict_folder_that_the_command_on_the_path_may_not(tools):
    assert refused(["docker", "create", "--tmpfs", "/strict:strictatime", IMAGE]) is None


# --- the folders of this computer ----------------------------------------------------------------------------------------

def test_a_link_in_the_folder_a_copy_writes_into_does_not_lead_out_of_it(tools, tmp_path):
    frame.run(["docker", "create", "--name", "mine", IMAGE], capture_output=True, check=True)
    place = tmp_path / "place"
    place.mkdir()
    (place / "out").symlink_to(Path(ACCOUNT_HOME) / ".ssh")
    assert refused(["docker", "cp", "mine:/logs/verifier/.", str(place)], allow=[place]) == "mount"
    assert not [c for c in tools.calls() if c[:1] == ["cp"]]
    (place / "out").unlink()
    assert refused(["docker", "cp", "mine:/logs/verifier/.", str(place)], allow=[place]) is None


@pytest.mark.parametrize("name", [".claude", ".codex", ".gemini", ".orca", ".docker", ".colima", ".kube", ".netrc"])
def test_no_folder_named_on_a_call_has_a_tools_own_folder_on_its_way(tools, tmp_path, name):
    place = tmp_path / name / "work"
    place.mkdir(parents=True)
    with pytest.raises(frame.FrameRefused) as said:
        frame.named_folder(str(place))
    assert said.value.said["reason"] == "mount"


def test_the_folder_the_sessions_program_keeps_in_the_home_folder_is_never_mounted_or_copied():
    home = Path(ACCOUNT_HOME)
    with pytest.raises(frame.FrameRefused) as said:
        frame._host_path_allowed(str(home / ".orca" / "x"), [home])
    assert said.value.said["reason"] == "mount"


# --- the end of a run's program --------------------------------------------------------------------------------------------

def test_what_a_program_left_behind_ends_with_the_run_even_when_the_program_ended_at_once(tools, tmp_path):
    left = tmp_path / "left"
    kept = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        code = frame.run_command(["sh", "-c", f'sleep 300 & echo $! > "{left}"'], [])
    finally:
        for sig, handler in kept.items():
            signal.signal(sig, handler)
    pid = int(left.read_text())
    alive = True
    try:
        deadline = time.monotonic() + 10
        while alive and time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
                time.sleep(0.1)
            except ProcessLookupError:
                alive = False
        assert not alive, "what the program left behind outlived the run"
    finally:
        if alive:
            os.kill(pid, signal.SIGKILL)
    assert code == 0


# --- the pilot's own calls --------------------------------------------------------------------------------------------------

def test_harbor_gets_nothing_that_points_its_container_tool_elsewhere():
    from dodambench import pilot
    env = pilot.child_env({"PATH": "/bin", "HOME": "/h", "DOCKER_HOST": "tcp://elsewhere:2375", "DOCKER_CONFIG": "/c",
                           "COMPOSE_FILE": "/x.yaml", "BUILDX_BUILDER": "b"}, "token")
    assert [name for name in env if name.startswith(("DOCKER_", "COMPOSE_", "BUILDX_"))] == [], env
    assert env["PATH"] == "/bin" and env["HOME"] == "/h"


def test_the_pilot_removes_only_what_is_listed_as_an_id_and_writes_the_ids_after_a_separator(tools):
    from dodambench import pilot
    whole = "f" * 64
    tools.list_as("container", "0123456789ab web-signup__python__abc__env\n--all web-signup__python__abc__env\n"
                               f"{whole} web-signup__python__abc__env\n1234567890ab other__project\n")
    tools.list_as("network", "abcdef012345 web-signup__python__abc__env\n")
    pilot.DockerContainers().remove("web-signup__python__abc__")
    removing = [c for c in tools.calls() if c[:1] == ["rm"] or c[:2] == ["network", "rm"]]
    assert removing == [["rm", "--force", "--", "0123456789ab", whole], ["network", "rm", "--", "abcdef012345"]], removing


# --- no image is fetched ------------------------------------------------------------------------------------------------

def test_every_start_the_frame_writes_fetches_no_image(tools):
    """The tool never fetches an image by its name for a start: a start whose image is not here fails in the tool.
    The frame writes it once, right after its mark and its id file; a start cannot bring its own."""
    frame.run(["docker", "create", "--name", "a", IMAGE], capture_output=True, check=True)
    frame.run(["docker", "run", "--rm", "--network", "none", IMAGE, "true"], capture_output=True, check=True)
    starts = [c for c in tools.calls() if c[:1] in (["create"], ["run"])]
    assert len(starts) == 2, starts
    for call in starts:
        assert call[5:7] == ["--pull", "never"] and call.count("--pull") == 1, call
    for words in (["docker", "run", "--pull", "always", IMAGE], ["docker", "run", "--pull=never", IMAGE],
                  ["docker", "create", "--pull", "missing", IMAGE]):
        assert refused(words) == "option", words


def test_the_settings_harbor_merges_fetch_no_image_for_its_service():
    """The file Harbor merges into its container settings names the language's image for its service by name; the
    tool fetches none, so a service whose image is not here fails instead of running one fetched by that name."""
    from dodambench.convert import container_settings
    from dodambench.task import load_task
    text = container_settings(load_task(REPO / "bench" / "tasks" / "cli-csv-json"))
    assert text.startswith("services:\n  main:\n") and "\n    pull_policy: never\n" in text, text



# --- the Gemini job's batch, its removal by label, and its refusal inside an agent ----------------------------------------

FIRST = "a1" * 32
SECOND = "b2" * 32
GEMINI_LABEL = "dodam-gemini-run=0123456789abcdef"


def test_the_attack_batch_takes_the_jobs_tools_puts_its_command_first_and_ends_with_the_run(tools, tmp_path):
    job = _job()
    repo = tmp_path / "checkout"
    repo.mkdir()
    settings = types.SimpleNamespace(frame_root=str(frame.ROOT), frame_tools=tools.tools())
    with job.attack_batch("attack", {"PATH": "/usr/bin:/bin", "KEEP": "1"}, repo, settings) as env:
        run = env["DODAM_FRAME_RUN"]
        folder = frame.ROOT / "runs" / run
        assert env == {"PATH": f"{folder / 'bin'}:/usr/bin:/bin", "KEEP": "1", "DODAM_FRAME_RUN": run,
                       "TMPDIR": str(folder / "tmp")}
        assert [held.run_id for held in job._BATCH] == [run]
        command = (folder / "bin" / "docker").read_text(encoding="utf-8")
        for name, path in tools.tools().items():
            assert f"{name!r}: {path!r}" in command, name
    assert job._BATCH == []
    assert not folder.exists()
    with job.attack_batch("review", {"PATH": "/usr/bin"}, repo, settings) as env:
        assert env == {"PATH": "/usr/bin"} and job._BATCH == []


def test_a_fault_while_the_attack_batch_ends_reaches_the_job(tools, tmp_path, monkeypatch):
    job = _job()
    repo = tmp_path / "checkout"
    repo.mkdir()
    settings = types.SimpleNamespace(frame_root=str(frame.ROOT), frame_tools=tools.tools())
    loader = job.container_frame

    def loaded():  # the job loads the frame by its path, a module of its own: its batch's end is made to fail
        module = loader()
        real_close = module.Batch.close

        def failing(self) -> None:
            real_close(self)
            raise RuntimeError("the end of the batch failed")
        module.Batch.close = failing
        return module
    monkeypatch.setattr(job, "container_frame", loaded)
    with pytest.raises(RuntimeError, match="the end of the batch failed"):
        with job.attack_batch("attack", {"PATH": "/usr/bin:/bin"}, repo, settings) as env:
            run = env["DODAM_FRAME_RUN"]
    assert job._BATCH == []
    assert not (frame.ROOT / "runs" / run).exists()


def test_the_jobs_removal_by_its_runs_label_reaches_the_tool_with_the_frames_environment_and_records_it(
        tools, tmp_path, monkeypatch):
    job = _job()
    answer = tmp_path / "answer"
    answer.mkdir()
    tools.add_container(FIRST, {"dodam-gemini-run": "0123456789abcdef"})
    tools.add_container(SECOND, {"dodam-gemini-run": "fedcba9876543210"})
    monkeypatch.setenv("DOCKER_HOST", "tcp://elsewhere:2375")
    job.remove_run_containers(GEMINI_LABEL, answer, 30, types.SimpleNamespace(frame_tools=tools.tools(),
                                                                             frame_root=str(frame.ROOT)))
    assert json.loads((answer / "containers.json").read_text()) == {
        "label": GEMINI_LABEL, "found": [FIRST], "removed": [FIRST], "fault": None}
    assert [c["id"] for c in tools.containers()] == [SECOND]
    assert tools.calls() == [["ps", "--all", "--quiet", "--no-trunc", "--filter", f"label={GEMINI_LABEL}"],
                             ["rm", "--force", FIRST]]
    # the job's frame is a module of its own, loaded from its file, so its platform is the interpreter's
    with monkeypatch.context() as asked:
        asked.setattr(frame, "PLATFORM", sys.platform)
        own = {"DOCKER_CONFIG": frame.tool_config(), "DOCKER_HOST": frame.daemon_address()}
    assert tools.envs() == [own] * 2


@pytest.mark.parametrize("setup, fault", [
    ("not_an_id", "container_listing"), ("missing_tool", "no_container_tool"), ("down", "container_tool"),
    ("frame_fails", "internal_ValueError"),
])
def test_the_jobs_removal_records_its_fault_by_a_fixed_word_and_removes_nothing(tools, tmp_path, monkeypatch, setup,
                                                                                 fault):
    job = _job()
    answer = tmp_path / "answer"
    answer.mkdir()
    tools.add_container("short", {"dodam-gemini-run": "0123456789abcdef"})
    given = tools.tools()
    if setup == "missing_tool":
        given["docker"] = "/nonexistent-frame-tool/docker"
    if setup == "down":
        (tools.data / "down").write_text("")
    if setup == "frame_fails":
        def failing():
            raise ValueError("x")
        monkeypatch.setattr(job, "container_frame", failing)
    job.remove_run_containers(GEMINI_LABEL, answer, 30, types.SimpleNamespace(frame_tools=given,
                                                                             frame_root=str(frame.ROOT)))
    assert json.loads((answer / "containers.json").read_text()) == {
        "label": GEMINI_LABEL, "found": [], "removed": [], "fault": fault}
    listing = ["ps", "--all", "--quiet", "--no-trunc", "--filter", f"label={GEMINI_LABEL}"]
    assert tools.calls() == ([listing] if setup in ("not_an_id", "down") else [])


def test_the_job_inside_an_agent_is_refused_before_it_takes_its_lock(tmp_path, monkeypatch):
    job = _job()
    monkeypatch.setattr(job, "inside_agent_reasons", lambda: ["CLAUDECODE"])
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    settings = types.SimpleNamespace(frame_root=str(tmp_path / "frame-root"), frame_tools={})
    assert job.run_job("attack", 7, settings, private) == {
        "kind": "attack", "number": 7, "status": "refused", "verdict": "none", "reasons": ["CLAUDECODE"],
        "private": None, "ran": False}
    assert list(private.iterdir()) == []

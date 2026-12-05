"""Pilot runner: the official Claude Code agent, through Harbor, on one source task per language.

Runs go one language at a time with the owner's subscription token. Before each run the runner reads
the agent's own rate-limit telemetry (the `rate_limit_event` lines of Claude Code's stream-json
output) from the previous run and refuses to start when the five-hour or the weekly window is at or
above its limit, when a window is rejected, or when the account has begun to use extra paid usage.
Because the agent does not report the five-hour window, a guard also caps this runner's own agent
minutes per rolling five hours; that is a guard, not a measurement.
The token is read here and handed to Harbor only through the child process environment. After every
run, and at the end of the batch whatever happened, the output is scanned for it; a file the scan cannot
read fails the scan, and reports never show the token. Harbor runs in its own process group: at the
time limit or on Ctrl-C it is asked to stop, then its group is ended, its containers are removed and
the batch stops. The token goes only to the pinned Harbor with Dodam's patch, which keeps it off host
command lines, and the host process table is watched for it while Harbor runs. Results go to
out/pilot/<UTC timestamp>/.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import tomllib
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from . import frame
from .convert import to_harbor
from .harbor_patch import HarborSetupError, check as harbor_setup_check
from .languages import LANGUAGES
from .proctable import ProcessTableWatch, process_table
from .task import load_task

BENCH = Path(__file__).resolve().parents[1]
REPO = BENCH.parent  # a token file inside it is refused
DEFAULT_TOKEN_FILE = Path("~/.dodam/claude-token-dodam")
DEFAULT_OUT = BENCH / "out" / "pilot"
DEFAULT_HARBOR = BENCH / ".harbor-venv" / "bin" / "harbor"
DEFAULT_MAX_PERCENT = 50.0
DEFAULT_PROCESS_INTERVAL = 0.5
# With the subscription token Harbor cannot tell where the agent sends its requests, so it adds no host
# to the agent's network allowlist; the agent reaches the model only through the hosts named here.
DEFAULT_AGENT_HOSTS = ("api.anthropic.com",)
SCAN_CHUNK = 1 << 20
RESET_MARGIN_SECONDS = 30
MAX_WAITS = 3
# A wait reads the guard file again at least this often: a pilot that is still going closes its entry
# within minutes, so a wait on it ends soon after, without polling the file every few seconds.
WAIT_STEP_SECONDS = 900.0
STATE_FILE = "state.json"
CREDENTIAL_NAMES = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
# Host variables that could steer the agent to another credential or provider.
DROPPED_ENV_PREFIXES = ("ANTHROPIC_", "CLAUDE_CODE_", "CLAUDE_FORCE_", "OPENAI_", "CODEX_", "GEMINI_",
                        "GOOGLE_API", "AWS_BEARER", "PYTHON",  # PYTHON*: Harbor's Python must load the checked Harbor
                        "DOCKER_", "COMPOSE_", "BUILDX_")  # nothing points Harbor's container tool elsewhere
# Ids of containers and networks as the container tool lists them, short or whole.
LISTED_ID = re.compile(r"[0-9a-f]{12,64}")


class PilotError(Exception):
    pass


class TokenLeak(PilotError):
    """The token was found in the output, or the scan could not read everything: the batch fails."""


# --- reading the agent's rate-limit telemetry --------------------------------------------------------------

def _json_objects(lines: Iterable[str]) -> Iterable[dict]:
    for raw in lines:
        text = raw.strip()
        if not text:
            continue
        if not text.startswith("{"):
            start = text.find("{")
            if start < 0:
                continue
            text = text[start:]
        try:
            obj = json.loads(text)
        except ValueError:
            continue
        if isinstance(obj, dict):
            yield obj


def parse_rate_limit_events(lines: Iterable[str]) -> list[dict]:
    """The raw `rate_limit_info` of every well-formed rate_limit_event line, in order."""
    infos = []
    for obj in _json_objects(lines):
        info = obj.get("rate_limit_info")
        if obj.get("type") == "rate_limit_event" and isinstance(info, dict) and isinstance(info.get("status"), str):
            infos.append(info)
    return infos


def normalize_percent(raw) -> float | None:
    """Utilization as a percent. Claude Code writes a fraction (0.25 meant 25% in the first real run), so
    the value is always read as one: anything above 1 is past the limit, never a small percent."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or math.isnan(raw) or raw < 0:
        return None
    return float(raw) * 100.0


def epoch_seconds(raw) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or math.isnan(raw):
        return None
    return raw / 1000.0 if raw > 1e11 else float(raw)


def _window(info: dict) -> dict:
    entry = {"utilization": info.get("utilization"), "resets_at": info.get("resetsAt"), "status": info.get("status")}
    if info.get("isUsingOverage"):
        entry["is_using_overage"] = True
    return entry


def latest_windows(infos: Iterable[dict]) -> dict[str, dict]:
    """The last known values of each window (five_hour, seven_day, ...) after reading the events in order.
    An event names its representative window (often without a utilization) and lists the windows it knows
    in unifiedWindows; both are merged, later values over earlier ones."""
    windows: dict[str, dict] = {}

    def put(name: str, entry: dict) -> None:
        merged = dict(windows.get(name, {}))
        merged.update({k: v for k, v in entry.items() if v is not None})
        merged.setdefault("utilization", None)
        merged.setdefault("resets_at", None)
        merged.setdefault("status", None)
        merged["utilization_pct"] = normalize_percent(merged["utilization"])
        windows[name] = merged

    for info in infos:
        put(str(info.get("rateLimitType") or "unknown"), _window(info))
        unified = info.get("unifiedWindows")
        if isinstance(unified, dict):
            for name, block in unified.items():
                if isinstance(block, dict):
                    put(str(name), _window(block))
    return windows


def first_windows(infos: Iterable[dict]) -> dict[str, dict]:
    """The values each window had in the first event that reported it: the closest thing to the start."""
    first: dict[str, dict] = {}
    for info in infos:
        for name, entry in latest_windows([info]).items():
            first.setdefault(name, entry)
    return first


REGULATED_WINDOWS = ("five_hour", "seven_day")


def unreported_windows(windows: dict[str, dict]) -> list[str]:
    """The regulated windows with no known utilization: their limit cannot be checked."""
    return [name for name in REGULATED_WINDOWS
            if (windows.get(name) or {}).get("utilization_pct") is None
            and normalize_percent((windows.get(name) or {}).get("utilization")) is None]


def utc_text(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- the start / stop decision -----------------------------------------------------------------------------

@dataclass
class Decision:
    start: bool
    reason: str = ""
    wait_until: float | None = None


def decide(windows: dict[str, dict], max_five_hour: float, max_weekly: float, now: float) -> Decision:
    """Start only when no known, still-open window is at or above its limit or rejected."""
    reasons: list[str] = []
    resets: list[float | None] = []
    for name in sorted(windows):
        w = windows[name]
        reset = epoch_seconds(w.get("resets_at"))
        if reset is not None and reset <= now:
            continue  # that window has reset since the value was seen
        pct = normalize_percent(w.get("utilization"))
        if pct is None:
            pct = w.get("utilization_pct")
        limit = max_five_hour if name == "five_hour" else max_weekly if name.startswith("seven_day") else None
        if w.get("is_using_overage"):
            reasons.append(f"{name}: the account has begun to use extra paid usage")
        elif w.get("status") == "rejected":
            reasons.append(f"{name}: status is rejected")
        elif limit is not None and pct is not None and pct >= limit:
            reasons.append(f"{name} utilization {pct:g}% is at or above the {limit:g}% limit")
        else:
            continue
        resets.append(reset)
    if not reasons:
        return Decision(True)
    wait = None if any(r is None for r in resets) else max(resets)
    return Decision(False, "; ".join(reasons), wait)


# --- the token and the child process ------------------------------------------------------------------------

def read_token(path: Path) -> str:
    """The bare token in a one-line file only its owner can read. Errors never contain the token."""
    path = Path(path).expanduser()
    if path.resolve().is_relative_to(Path(REPO).resolve()):
        raise PilotError(f"the token file {path} is inside the repository; keep it outside, for example in ~/.dodam")
    try:
        mode = path.stat().st_mode
    except OSError as err:
        raise PilotError(f"cannot read the token file {path}: {err.strerror}") from None
    if mode & 0o077:
        raise PilotError(f"the token file {path} must be readable by its owner only (mode 600)")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise PilotError(f"cannot read the token file {path}") from None
    token = text.rstrip("\r\n")
    if not token or re.search(r"\s", token):
        raise PilotError(f"the token file {path} must hold one bare token on a single line")
    return token


TOKEN_NAMES = ("CLAUDE_CODE_OAUTH_TOKEN",)  # the names the token is handed to Harbor and its agent under


def token_names_problem() -> str | None:
    """A name the token would go under that the patched Harbor would put on the command line as NAME=VALUE."""
    from . import harbor_patch
    unlisted = [n for n in TOKEN_NAMES if n not in harbor_patch.CREDENTIALS_BY_NAME]
    if unlisted:
        return (f"refusing to use the token: the patched Harbor would pass {', '.join(unlisted)} with its value "
                "on the command line")
    return None


def child_env(base: dict[str, str], token: str) -> dict[str, str]:
    """The environment of the Harbor process: the token and the OAuth flag, no API key of any kind."""
    env = {k: v for k, v in base.items() if not k.startswith(DROPPED_ENV_PREFIXES)}
    for name in TOKEN_NAMES:
        env[name] = token
    env["CLAUDE_FORCE_OAUTH"] = "1"
    return env


def resolve_program(program: Path, path: str | None) -> Path:
    """The absolute path the child process will run: a bare name is looked up in its PATH, as Popen does."""
    text = str(program)
    if os.sep not in text:
        found = shutil.which(text, path=path)
        if not found:
            raise PilotError(f"cannot find {text} on PATH")
        return Path(found).absolute()
    return Path(text).absolute()


def check_harbor(harbor: Path) -> None:
    """Refuse to hand the token to a Harbor that is not the pinned release with Dodam's patch. This keeps the pilot
    from using a wrong, unpatched or drifted Harbor by accident; it is no defence against a hostile process of the
    same user, which could read the token file itself."""
    try:
        harbor_setup_check(Path(harbor))
    except HarborSetupError as err:
        raise PilotError(f"refusing to use the token: {err}") from None


def parse_claude_version(text: str) -> str:
    m = re.match(r"\s*(\d+\.\d+\.\d+)\b", text)
    if not m:
        raise PilotError("cannot read a version from `claude --version`")
    return m.group(1)


def host_claude_version() -> str:
    try:
        out = subprocess.run(["claude", "--version"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError) as err:
        raise PilotError(f"cannot run `claude --version`: {err}") from None
    return parse_claude_version(out)


def harbor_command(harbor: Path, task_dir: Path, jobs_dir: Path, job_name: str, claude_version: str,
                   model: str | None = None, env_type: str = "docker",
                   allow_hosts: Iterable[str] = DEFAULT_AGENT_HOSTS) -> list[str]:
    """The Harbor command. Credentials are never arguments: Harbor reads them from its environment.
    The allowed hosts apply to the agent's phase only; the verifier keeps no network."""
    cmd = [str(harbor), "run", "-p", str(task_dir), "-a", "claude-code", "--ak", f"version={claude_version}",
           "-e", env_type, "-o", str(jobs_dir), "--job-name", job_name, "-n", "1", "--yes", "-q"]
    for host in allow_hosts:
        cmd += ["--allow-agent-host", host]
    if model:
        cmd += ["-m", model]
    return cmd


Runner = Callable[[list[str], dict[str, str], Path, float], int]
TIMEOUT_RETURNCODE = 124
# Harbor stops and removes the agent's and the verifier's containers when it is interrupted; give it time.
STOP_GRACE_SECONDS = 300.0
TERM_GRACE_SECONDS = 60.0
# Room above the task's own agent and judge limits for building the environments and installing the agent.
SETUP_MARGIN_SECONDS = 1800


def harbor_time_limit(task) -> float:
    """Longer than Harbor may take by its own limits: each step's agent and judge time-outs, plus room
    for building and starting the environments and installing the agent."""
    limits = getattr(task, "limits", None) or {}
    missing = [k for k in ("agent_timeout_sec", "verifier_timeout_sec") if not _finite(limits.get(k), 1e-9)]
    if missing:
        raise PilotError(f"task {task.id} gives no {' and no '.join(missing)} in its limits, so the time Harbor may "
                         "take cannot be known; add them to the task")
    per_step = limits["agent_timeout_sec"] + limits["verifier_timeout_sec"]
    return float(per_step * len(task.steps) + SETUP_MARGIN_SECONDS)


def _signal_group(proc: subprocess.Popen, sig: int, errors: list[str] | None = None) -> bool:
    """Send sig to Harbor's process group; False when the group is gone or refuses it. A refusal while Harbor still
    runs is noted in errors; a group of ended, uncollected processes refuses signals on macOS and counts as gone."""
    try:
        os.killpg(proc.pid, sig)
        return True
    except ProcessLookupError:
        return False
    except PermissionError as err:
        if errors is not None and proc.poll() is None:
            errors.append(f"{signal.Signals(sig).name} to Harbor's process group was refused ({err})")
        return False


def stop_process_group(proc: subprocess.Popen, grace: float, term_grace: float,
                       announce: Callable[[], None] | None = None, sent: list[str] | None = None,
                       errors: list[str] | None = None) -> None:
    """Ask Harbor to stop as Ctrl-C does, so it removes its containers; then SIGTERM, which Harbor also
    turns into a clean stop; then kill whatever is left of its process group. The group's first signal goes
    out before anything else; what the pilot has to say is printed only after it, while it waits. Every signal
    that went out is added to sent. When the group is gone or refuses signals there is nothing to wait for; if it
    refuses them while Harbor still runs, Harbor itself is killed."""
    for sig, wait in ((signal.SIGINT, grace), (signal.SIGTERM, term_grace)):
        delivered = _signal_group(proc, sig, errors)
        if delivered and sent is not None:
            sent.append(sig.name)
        if announce is not None:
            announce, say = None, announce
            say()
        if not delivered or _wait_saying(proc, wait):
            break
    if _signal_group(proc, signal.SIGKILL, errors):  # anything Harbor left running in its group
        if sent is not None:
            sent.append("SIGKILL")
    elif proc.poll() is None:
        proc.kill()
        if sent is not None:
            sent.append("SIGKILL to Harbor alone")
        if errors is not None:
            errors.append("Harbor itself was killed; processes it started may still be running")
    proc.wait()


class WatchStop(PilotError):
    """The process-table watch asked the runner to stop Harbor."""


class StopRequest:
    """The process-table watch's stop, carried out by the runner, so that one stop owns Harbor's process group.

    The watch calls ask (its stop) from its own thread. The runner, which waits on Harbor in short steps, sees the
    request within a fifth of a second and stops the group by its own stop path: further signals held, the group
    stopped first, every later step through the step helper, the group confirmed gone. If the runner is already
    stopping the group (at the time limit, after a stop signal or an error), that stop serves. Every stop of the
    group in the runner, and the leftover step, add the signals they send to `sent` (the watch's own list, set
    before Harbor starts), refusals to `errors`, and what began the stop to `by`; ask returns `by` once the runner
    is done (None when Harbor had ended without a stop)."""

    def __init__(self):
        self.asked, self.done = threading.Event(), threading.Event()
        self.sent: list[str] = []
        self.errors: list[str] = []
        self.by: str | None = None  # "the watch", "the time limit", "a stop signal" or "an error"

    def ask(self, proc: subprocess.Popen, sent: list[str]) -> str | None:
        self.asked.set()
        self.done.wait(timeout=STOP_GRACE_SECONDS + TERM_GRACE_SECONDS + 2 * CONFIRM_SECONDS + 60)
        return self.by

    def begun_by(self, cause: str) -> None:
        if self.by is None:
            self.by = cause


def _wait_for(proc: subprocess.Popen, timeout: float, stop_request: StopRequest | None) -> int:
    """proc.wait(timeout), except that a stop the process-table watch asked for, while Harbor runs, ends it."""
    if stop_request is None:
        return proc.wait(timeout=timeout)
    end = time.monotonic() + timeout
    while True:
        if stop_request.asked.is_set() and proc.poll() is None:
            _gate().stop_begun()  # from here on further signals are held: no gap before the stop path's first line
            raise WatchStop("the process-table watch found the token on a command line or could not read the table")
        left = end - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired(proc.args, timeout)
        try:
            return proc.wait(timeout=min(0.2, left))
        except subprocess.TimeoutExpired:
            continue


def _wait_saying(proc: subprocess.Popen, wait: float) -> bool:
    """Wait up to wait seconds for Harbor to exit, printing the notices of held signals as they come."""
    end = time.monotonic() + wait
    while True:
        _gate().flush_notices()
        left = end - time.monotonic()
        if left <= 0:
            return proc.poll() is not None
        try:
            proc.wait(timeout=min(1.0, left))
            return True
        except subprocess.TimeoutExpired:
            continue


# How long to wait for Harbor's process group to be confirmed gone after it was stopped or exited.
CONFIRM_SECONDS = 30.0
# Harbor process groups this pilot started and has not yet confirmed gone.
_live_groups: set[int] = set()


def _group_gone(pgid: int, within: float) -> bool:
    """Whether no process of the group is left, waiting up to within seconds for it."""
    end = time.monotonic() + within
    while _signal_pgid(pgid, 0):
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)
    return True


def _confirm_gone(pgid: int) -> None:
    if _group_gone(pgid, CONFIRM_SECONDS):
        _live_groups.discard(pgid)


def harbor_groups_left() -> list[int]:
    """The Harbor process groups this pilot started that are not confirmed gone."""
    for pgid in list(_live_groups):
        if _group_gone(pgid, 0.0):
            _live_groups.discard(pgid)
    return sorted(_live_groups)


def run_subprocess(cmd: list[str], env: dict[str, str], log_path: Path, timeout: float, *,
                   grace: float = STOP_GRACE_SECONDS, term_grace: float = TERM_GRACE_SECONDS,
                   on_start: Callable[[subprocess.Popen], StopRequest | None] | None = None) -> int:
    """Run Harbor in its own process group. At the time limit, on a stop signal, or when the process-table watch
    asks, stop the whole group; no further signal can cut that stop short. The group stays registered until it is
    confirmed gone. `on_start` gets the process once it is registered and may return the watch's StopRequest."""
    gate = _gate()
    proc: subprocess.Popen | None = None
    stop_request: StopRequest | None = None
    log = open(log_path, "ab")  # when Harbor's log cannot be opened, nothing has started yet
    try:
        # Harbor's start, the wait, ending what it left behind and the confirmation are one try. On every way out
        # that is not a clean confirmation, stopping the whole group is the first thing that happens; the steps
        # after it (the pilot's line in Harbor's log, the confirmation) cannot skip it or each other.
        try:
            with gate.holding():  # Harbor is never started without being registered
                proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                        stderr=subprocess.STDOUT, start_new_session=True)
                _live_groups.add(proc.pid)
            gate.raise_held()
            if on_start is not None:
                stop_request = on_start(proc)
            try:
                code = _wait_for(proc, timeout, stop_request)
            except subprocess.TimeoutExpired:
                gate.stop_begun()
                if stop_request is not None:
                    stop_request.begun_by("the time limit")
                stop_process_group(proc, grace, term_grace, sent=_sent(stop_request), errors=_errors(stop_request),
                                   announce=lambda: _say(f"pilot: the run hit its time limit of {timeout:g} s: {STOPPING}"))
                gate.step("the pilot's line in Harbor's log", lambda: _log_line(
                    log, b"\npilot: harbor did not finish within the time limit; it and its processes were stopped\n"))
                code = TIMEOUT_RETURNCODE
            else:
                end_leftover_processes(proc.pid, term_grace, sent=_sent(stop_request))
            _confirm_gone(proc.pid)
            return code
        except BaseException as err:
            gate.stop_begun()
            if proc is not None and proc.pid in _live_groups:  # a group already confirmed gone is not stopped again
                watched = isinstance(err, WatchStop)
                if stop_request is not None:
                    stop_request.begun_by("the watch" if watched else "a stop signal"
                                          if isinstance(err, KeyboardInterrupt) else "an error")
                if watched:
                    say = lambda: (_say(f"pilot: {err}: {STOPPING}"), gate.flush_notices())  # noqa: E731
                    line = b"\npilot: the process-table watch asked for a stop; harbor and its processes were stopped\n"
                else:
                    say = gate.flush_notices
                    line = b"\npilot: interrupted; harbor and its processes were stopped\n"
                stop_process_group(proc, grace, term_grace, announce=say, sent=_sent(stop_request),
                                   errors=_errors(stop_request))
                gate.step("the pilot's line in Harbor's log", lambda: _log_line(log, line))
                _confirm_gone(proc.pid)
            raise
    finally:
        if stop_request is not None:
            stop_request.done.set()  # the watch's stop is over, whichever way the run ended
        gate.step("closing Harbor's log", log.close)


def _log_line(log, text: bytes) -> None:
    log.write(text)
    log.flush()


def _signal_pgid(pgid: int, sig: int) -> bool:
    """Send sig to the process group; False when the group no longer exists."""
    try:
        os.killpg(pgid, sig)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def end_leftover_processes(pgid: int, term_grace: float, sent: list[str] | None = None) -> None:
    """End what a Harbor that exited on its own left running in its process group: SIGTERM, then SIGKILL. Each
    signal the group took is added to sent, as sent to what Harbor left (Harbor itself was not stopped)."""
    if not _signal_pgid(pgid, 0):
        return
    if _delivered(pgid, signal.SIGTERM) and sent is not None:
        sent.append("SIGTERM to what Harbor left")
    end = time.monotonic() + term_grace
    while _signal_pgid(pgid, 0) and time.monotonic() < end:
        time.sleep(0.05)
    if _delivered(pgid, signal.SIGKILL) and sent is not None:
        sent.append("SIGKILL to what Harbor left")


def _delivered(pgid: int, sig: int) -> bool:
    """Send sig to the process group; True only when the group took it."""
    try:
        os.killpg(pgid, sig)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def _sent(stop_request: StopRequest | None) -> list[str] | None:
    return stop_request.sent if stop_request is not None else None


def _errors(stop_request: StopRequest | None) -> list[str] | None:
    return stop_request.errors if stop_request is not None else None


def _docker(args: list[str], **kwargs) -> subprocess.CompletedProcess:
    """The pilot's own calls of the container tool, outside the frame's table (Harbor's containers carry no mark
    of the frame): the tool at the frame's fixed place, with the environment the frame builds, never one found on
    the path."""
    program = frame.tool("docker")
    if program is None:
        raise PilotError("the container tool is not at its fixed place")
    return subprocess.run([program, *args], env=frame.tool_env(), **kwargs)


def image_present(image: str) -> None:
    result = _docker(["image", "inspect", image], capture_output=True)
    if result.returncode != 0:
        raise PilotError(f"the image {image} is not in Docker; build it from bench/images (see its README)")


def task_trial_prefix(task_id: str) -> str:
    """The start of the compose project names of every trial of the task, in any language. Harbor names a trial
    after its task folder ("<task id>__<language>") cut to 32 characters with any trailing "_" and "-" removed,
    then "__" and 7 random characters; this keeps the part all languages share, also for a long task id."""
    return compose_prefix(f"{task_id}__"[:32].rstrip("_-"))


def compose_prefix(task_folder_name: str) -> str:
    """Harbor names each Docker compose project after the trial: the task folder name, two underscores and
    a random id, in lower case, with a suffix for the agent's or the verifier's environment. Every project
    of a run of this task folder starts with this."""
    return re.sub(r"[^a-z0-9_-]", "-", task_folder_name.lower()) + "__"


def run_trials(job_dir: Path) -> list[str]:
    """The trial folders Harbor created for this run. Harbor writes a trial's folder before it starts any of
    its environments, and names every compose project of the trial after it."""
    try:
        return sorted(p.name for p in Path(job_dir).iterdir() if p.is_dir())
    except OSError:
        return []


def remove_run_containers(docker, job_dir: Path) -> list[str]:
    """Remove the containers and networks of this run's trials only; nothing when Harbor created no trial.
    Returns the projects that still have containers."""
    left: list[str] = []
    for trial in run_trials(job_dir):
        left += docker.remove(compose_prefix(trial))
    return left


class DockerContainers:
    """The containers and networks Harbor's Docker environments create, found by compose project."""

    def _by_project(self, kind: str) -> dict[str, list[str]]:
        cmd = [kind, "ls", "-a"] if kind == "container" else [kind, "ls"]
        cmd += ["--filter", "label=com.docker.compose.project",
                "--format", '{{.ID}} {{.Label "com.docker.compose.project"}}']
        result = _docker(cmd, capture_output=True, text=True, timeout=120)
        if result.returncode != 0:
            raise PilotError(f"cannot list Docker {kind}s: {result.stderr.strip()[:200]}")
        projects: dict[str, list[str]] = {}
        for line in result.stdout.splitlines():
            ident, _, project = line.strip().partition(" ")
            if LISTED_ID.fullmatch(ident) and project:
                projects.setdefault(project, []).append(ident)
        return projects

    def leftovers(self, prefix: str) -> list[str]:
        return sorted(p for p in self._by_project("container") if p.startswith(prefix))

    def remove(self, prefix: str) -> list[str]:
        """Remove the containers, then the networks, of every project with this prefix; return the
        projects that still have containers."""
        for project, ids in self._by_project("container").items():
            if project.startswith(prefix):
                _docker(["rm", "--force", "--", *ids], capture_output=True, timeout=300)
        for project, ids in self._by_project("network").items():
            if project.startswith(prefix):
                _docker(["network", "rm", "--", *ids], capture_output=True, timeout=120)
        return self.leftovers(prefix)


# --- the leak scan and the verifier check ----------------------------------------------------------------------

TOKEN_MASK = "<token>"


def mask(text: str, token: str) -> str:
    """The text with the token replaced, for anything that is printed or written."""
    return text.replace(token, TOKEN_MASK) if token else text


def _file_has(path: Path, needle: bytes) -> bool | None:
    """Whether the file's bytes contain the needle; None when the file cannot be read."""
    keep = len(needle) - 1
    tail = b""
    try:
        with open(path, "rb") as f:
            while chunk := f.read(SCAN_CHUNK):
                buf = tail + chunk
                if needle in buf:
                    return True
                tail = buf[-keep:] if keep else b""
    except OSError:
        return None
    return False


def _scan(root: Path, token: str) -> tuple[list[Path], list[Path]]:
    """The paths whose name or bytes hold the token, and the files and folders that could not be read."""
    needle = token.encode("utf-8")
    hits: list[Path] = []
    unchecked: list[Path] = []
    if not root.exists() and not root.is_symlink():
        return hits, unchecked
    if not root.is_dir():
        if token in root.name:
            hits.append(root)
        elif not root.is_symlink():
            found = _file_has(root, needle)
            (unchecked if found is None else hits if found else []).append(root)
        return hits, unchecked

    def could_not_open(err: OSError) -> None:
        unchecked.append(Path(err.filename) if err.filename else root)

    for dirpath, dirnames, filenames in os.walk(root, onerror=could_not_open):
        for name in dirnames + filenames:
            if token in name:
                hits.append(Path(dirpath, name))
        for name in filenames:
            path = Path(dirpath, name)
            if token in name or path.is_symlink() or not path.is_file():
                continue  # links point elsewhere; pipes and sockets hold no bytes
            found = _file_has(path, needle)
            if found is None:
                unchecked.append(path)
            elif found:
                hits.append(path)
    return sorted(set(hits)), sorted(set(unchecked))


def scan_for_token(root: Path, token: str) -> list[Path]:
    """Every path under root (or root itself) whose name or bytes contain the token. For tests and
    internal checks only: these paths may hold the token, so report them through check_for_token."""
    return _scan(Path(root), token)[0]


@dataclass
class LeakScan:
    hits: list[str]
    unchecked: list[str]

    @property
    def clean(self) -> bool:
        return not self.hits and not self.unchecked

    def as_dict(self) -> dict:
        return {"clean": self.clean, "hits": self.hits, "unchecked": self.unchecked}

    def message(self, where: str) -> str:
        parts = []
        if self.hits:
            parts.append(f"the token was found in {len(self.hits)} file(s) {where}: " + ", ".join(self.hits))
        if self.unchecked:
            parts.append(f"{len(self.unchecked)} file(s) or folder(s) {where} could not be read, so the token "
                         "could not be ruled out: " + ", ".join(self.unchecked))
        return "; ".join(parts)


def check_for_token(root: Path, token: str) -> LeakScan:
    """The scan of root, with paths relative to it and the token masked in every one of them."""
    root = Path(root)
    base = root if root.is_dir() else root.parent
    hits, unchecked = _scan(root, token)

    def show(path: Path) -> str:
        try:
            text = str(path.relative_to(base))
        except ValueError:
            text = str(path)
        return mask(text, token)

    return LeakScan([show(p) for p in hits], [show(p) for p in unchecked])


def assert_no_leak(root: Path, token: str, where: str = "in the output") -> None:
    scan = check_for_token(root, token)
    if not scan.clean:
        raise TokenLeak(scan.message(where))


def _verifier_envs(obj, where: str) -> list[str]:
    problems = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key == "verifier" and isinstance(value, dict) and value.get("env"):
                names = sorted(value["env"]) if isinstance(value["env"], dict) else ["?"]
                problems.append(f"{where}: the verifier has environment variables ({', '.join(names)})")
            problems += _verifier_envs(value, where)
    elif isinstance(obj, list):
        for item in obj:
            problems += _verifier_envs(item, where)
    return problems


def verifier_env_problems(task_dir: Path, job_dir: Path | None = None) -> list[str]:
    """Anything that would hand the judging environment a credential or a way out: a verifier that is not
    in its own environment or has network, environment settings for the verifier in the task or in a
    trial config, or credential names in the files the verifier gets."""
    task_dir = Path(task_dir)
    config = tomllib.loads((task_dir / "task.toml").read_text(encoding="utf-8"))
    problems = _verifier_envs(config, "task.toml")
    verifier = config.get("verifier") if isinstance(config.get("verifier"), dict) else {}
    if verifier.get("environment_mode") != "separate":
        problems.append('task.toml: the verifier must run in its own environment (environment_mode = "separate")')
    if verifier.get("network_mode") != "no-network":
        problems.append('task.toml: the verifier must have no network (network_mode = "no-network")')
    for tests in [task_dir / "tests", *sorted((task_dir / "steps").glob("*/tests"))]:
        for path in sorted(p for p in tests.rglob("*") if p.is_file()):
            data = path.read_bytes()
            if any(name.encode() in data for name in CREDENTIAL_NAMES):
                problems.append(f"{path.relative_to(task_dir)}: names a credential variable")
    if job_dir is not None:
        for trial_config in sorted(Path(job_dir).rglob("config.json")):
            try:
                problems += _verifier_envs(json.loads(trial_config.read_text(encoding="utf-8")),
                                           str(trial_config.relative_to(job_dir)))
            except ValueError:
                continue
    return problems


# --- reading what Harbor and the agent wrote ------------------------------------------------------------------------

def _seconds(timing) -> float | None:
    if not isinstance(timing, dict) or not timing.get("started_at") or not timing.get("finished_at"):
        return None
    start = datetime.fromisoformat(timing["started_at"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(timing["finished_at"].replace("Z", "+00:00"))
    return (end - start).total_seconds()


def _error(info) -> str | None:
    if not info:
        return None
    return f"{info.get('exception_type', 'Error')}: {info.get('exception_message', '')}"


def _trial_result(job_dir: Path) -> Path:
    for path in sorted(Path(job_dir).glob("*/result.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if isinstance(data, dict) and "trial_name" in data:
            return path
    raise PilotError(f"no trial result under {job_dir}")


def read_trial(job_dir: Path) -> dict:
    """Step rewards, tokens and times of the one trial of a job."""
    path = _trial_result(job_dir)
    data = json.loads(path.read_text(encoding="utf-8"))
    steps = []
    for sr in data.get("step_results") or []:
        rewards = ((sr.get("verifier_result") or {}).get("rewards")) or {}
        agent = sr.get("agent_result") or {}
        steps.append({
            "step": sr.get("step_name"),
            "reward": rewards.get("reward"),
            "rewards": rewards,
            "agent_seconds": _seconds(sr.get("agent_execution")),
            "verifier_seconds": _seconds(sr.get("verifier")),
            "tokens": {"input": agent.get("n_input_tokens"), "cache": agent.get("n_cache_tokens"),
                       "output": agent.get("n_output_tokens"), "cost_usd": agent.get("cost_usd")},
            "error": _error(sr.get("exception_info")),
        })
    final = ((data.get("verifier_result") or {}).get("rewards") or {}).get("reward")
    if final is None and steps:
        final = steps[-1]["reward"]
    return {"trial": data.get("trial_name"), "trial_dir": str(path.parent), "reward": final, "steps": steps,
            "error": _error(data.get("exception_info")),
            "harbor_wall_seconds": _seconds({"started_at": data.get("started_at"), "finished_at": data.get("finished_at")})}


def agent_windows(job_dir: Path) -> list[tuple[float, float]]:
    """Start and end (epoch seconds) of each step's agent phase in the trial's result; empty when unreadable."""
    try:
        data = json.loads(_trial_result(job_dir).read_text(encoding="utf-8"))
        windows = []
        for sr in data.get("step_results") or [data]:
            timing = sr.get("agent_execution") or {}
            if timing.get("started_at") and timing.get("finished_at"):
                start = datetime.fromisoformat(timing["started_at"].replace("Z", "+00:00")).timestamp()
                windows.append((start, start + _seconds(timing)))
        return windows
    except Exception:  # only used to count samples; Harbor's output is judged elsewhere
        return []


def read_agent_output(job_dir: Path, step_order: list[str] | None = None) -> dict:
    """The rate-limit infos (in step order), model, Claude Code version, summed usage and the agent's own
    error results of the agent logs."""
    files = sorted(Path(job_dir).glob("*/steps/*/agent/claude-code.txt")) + sorted(Path(job_dir).glob("*/agent/claude-code.txt"))
    order = {name: i for i, name in enumerate(step_order or [])}
    files.sort(key=lambda p: (order.get(p.parent.parent.name, len(order)), p.parent.parent.name))
    out = {"rate_limit_infos": [], "model": None, "claude_code_version": None, "errors": [],
           "usage": {"input": 0, "cache_read": 0, "cache_creation": 0, "output": 0, "cost_usd": 0.0, "num_turns": 0}}
    usage = out["usage"]
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace").splitlines()
        out["rate_limit_infos"] += parse_rate_limit_events(text)
        for obj in _json_objects(text):
            if obj.get("type") == "system" and obj.get("subtype") == "init":
                out["model"] = out["model"] or obj.get("model")
                out["claude_code_version"] = out["claude_code_version"] or obj.get("claude_code_version")
            elif obj.get("type") == "result":
                u = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
                usage["input"] += u.get("input_tokens") or 0
                usage["output"] += u.get("output_tokens") or 0
                usage["cache_read"] += u.get("cache_read_input_tokens") or 0
                usage["cache_creation"] += u.get("cache_creation_input_tokens") or 0
                usage["cost_usd"] += obj.get("total_cost_usd") or 0.0
                usage["num_turns"] += obj.get("num_turns") or 0
                if not out["model"] and isinstance(obj.get("modelUsage"), dict) and obj["modelUsage"]:
                    out["model"] = next(iter(obj["modelUsage"]))
                subtype = str(obj.get("subtype") or "")
                if obj.get("is_error") is True or subtype.startswith("error"):
                    out["errors"].append({"step": path.parent.parent.name, "subtype": subtype or None,
                                          "is_error": obj.get("is_error")})
    return out


# --- the five-hour guard -----------------------------------------------------------------------------------------------

FIVE_HOURS = 5 * 3600
DEFAULT_GUARD_MINUTES = 30.0
# The guard protects the account, not one output folder or one token file, so its state is one file per user:
# every pilot this user runs shares one allowance, whatever token file or --out folder it uses. Its folder is
# ~/.dodam, or the folder in DODAM_PILOT_GUARD_DIR (the tests use that to keep it in their own folders).
GUARD_FILE = "pilot-guard.json"
GUARD_DIR_ENV = "DODAM_PILOT_GUARD_DIR"
GUARD_NOTE = ("a guard on this runner's own agent time per rolling five hours, not a measurement of the "
              "account's five-hour usage: the agent does not report that window, and the owner's own use "
              "of the account is not counted")


def agent_minutes(runs: Iterable[dict], now: float) -> float:
    """This runner's agent minutes that may lie in the five hours before now (never fewer)."""
    return sum(_counted(r)[0] for r in _inside(runs, now)) / 60.0


def _finite(value, minimum: float = 0.0) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
            and value >= minimum)


def _counted(run: dict) -> tuple[float, float | None]:
    """The seconds a run counts for, and until when it may lie in a window. A finished run counts its agent
    time until its end. A run with no recorded end may still be going, or its pilot died: it counts its
    whole possible duration until its start plus that duration (None when even that is unknown)."""
    end = _end(run)
    if end is not None:
        return float(run.get("agent_seconds") or 0.0), end
    limit, started = run.get("max_seconds"), run.get("started_at")
    if _finite(limit) and _finite(started):
        return float(limit), float(started) + float(limit)
    agent = run.get("agent_seconds")
    return (float(agent) if _finite(agent) else math.inf), None


def _end(run: dict) -> float | None:
    try:
        return float(run["ended_at"])
    except (KeyError, TypeError, ValueError):
        return None


def _inside(runs: Iterable[dict], now: float) -> list[dict]:
    """The runs whose agent time may lie in the last five hours. A run counts in full until its end leaves
    the window, so recent work of a run that started earlier is never dropped; a run with no end time
    counts as still going."""
    out = []
    for r in runs:
        if not isinstance(r, dict):
            continue
        reach = _counted(r)[1]
        if reach is None or reach > now - FIVE_HOURS:
            out.append(r)
    return out


def guard_decision(runs: Iterable[dict], limit_minutes: float, now: float) -> Decision:
    """Start only while this runner's agents worked less than the limit in runs that ended in the last five
    hours or have no end time."""
    inside = sorted(_inside(runs, now), key=lambda r: (_counted(r)[1] is None, _counted(r)[1] or 0.0))
    used = sum(_counted(r)[0] for r in inside) / 60.0
    if used < limit_minutes:
        return Decision(True)
    remaining, wait = used, None
    for r in inside:  # the time when enough of the earliest runs have left the window
        seconds, reach = _counted(r)
        if reach is None:
            wait = None  # a run whose reach is unknown never leaves the window by itself
            break
        remaining -= seconds / 60.0
        wait = reach + FIVE_HOURS
        if remaining < limit_minutes:
            break
    open_runs = sum(1 for r in inside if _end(r) is None)
    counted = "an unknown number of" if math.isinf(used) else f"{used:.1f}"
    also = (f", {open_runs} of them with no recorded end, each counted at its whole time limit (a run still "
            "going, or one whose pilot died)" if open_runs else "")
    return Decision(False, f"five-hour guard: this runner's agents count {counted} minutes in runs that ended in "
                           f"the last five hours or may still be going{also}, at or above the "
                           f"{limit_minutes:g}-minute limit ({GUARD_NOTE})", wait)


def start_decision(windows: dict[str, dict], runs: list[dict], max_five_hour: float, max_weekly: float,
                   guard_minutes: float, now: float) -> Decision:
    stops = [d for d in (decide(windows, max_five_hour, max_weekly, now), guard_decision(runs, guard_minutes, now))
             if not d.start]
    if not stops:
        return Decision(True)
    wait = None if any(d.wait_until is None for d in stops) else max(d.wait_until for d in stops)
    return Decision(False, "; ".join(d.reason for d in stops), wait)


# --- state between runs and the batch ---------------------------------------------------------------------------------

def _read_state(out_root: Path) -> dict:
    try:
        data = json.loads((Path(out_root) / STATE_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_state(out_root: Path) -> dict[str, dict]:
    windows = _read_state(out_root).get("windows")
    return windows if isinstance(windows, dict) else {}


def guard_path(token_file: Path | None = None) -> Path:
    """The guard's file: one per user, whatever token file the pilot uses."""
    folder = os.environ.get(GUARD_DIR_ENV) or str(DEFAULT_TOKEN_FILE.parent)
    return Path(folder).expanduser() / GUARD_FILE


GUARD_VERSION = 1
NO_RUN_STARTED = "No run was started."
REPAIR_ADVICE = ("Repair it, or move it aside only when no pilot has used this token in the last five hours: "
                 "the guard then starts from nothing.")
WRITE_ADVICE = "Make the file and its folder writable for this user."


class GuardError(PilotError):
    """The guard's file cannot be used, so the guard cannot vouch for a start."""

    def __init__(self, path: Path, reason: str, advice: str, consequence: str = NO_RUN_STARTED):
        self.path, self.reason, self.advice = path, reason, advice
        super().__init__(self.saying(consequence))

    def saying(self, consequence: str) -> str:
        return f"the five-hour guard file {self.path} {self.reason}. {consequence} {self.advice}"


class Guard:
    """The five-hour guard's file beside the token: a versioned JSON document listing this runner's runs.

    Every change is read, change and write under an exclusive lock on a lock file beside it, so deciding a
    start and entering it is one step for every pilot on this token. A run is entered before Harbor starts,
    with no end and its whole possible duration, and gets its end when it is over; a pilot that dies leaves
    the entry open, and an open entry counts that whole duration. Every write goes whole to the disk: a
    temporary file, fsync, rename, fsync of the folder; the file is mode 0600 and never holds the token. A
    file that is damaged, unreadable or cannot be written stops the start; only a missing file is a first use.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock_path = self.path.with_name(self.path.name + ".lock")

    @contextmanager
    def locked(self):
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as err:
            raise GuardError(self.path, f"cannot be written: its lock file cannot be opened ({err.strerror})",
                             WRITE_ADVICE) from None
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)  # closing it releases the lock

    def read(self) -> list[dict]:
        """The runs in the file; none when there is no file yet. Call it under the lock."""
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return []
        except OSError as err:
            raise GuardError(self.path, f"cannot be read ({err.strerror})", REPAIR_ADVICE) from None
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise GuardError(self.path, "is not whole JSON (it may have been cut off)", REPAIR_ADVICE) from None
        if not isinstance(data, dict) or data.get("version") != GUARD_VERSION or not isinstance(data.get("runs"), list):
            raise GuardError(self.path, f"is not in this runner's format (version {GUARD_VERSION} with a list of runs)",
                             REPAIR_ADVICE)
        if not all(self._valid(r) for r in data["runs"]):
            raise GuardError(self.path, "holds a run this runner cannot read", REPAIR_ADVICE)
        return data["runs"]

    @staticmethod
    def _valid(run) -> bool:
        if not isinstance(run, dict) or not isinstance(run.get("id"), str):
            return False
        started, limit = run.get("started_at"), run.get("max_seconds")
        if not (_finite(started) and _finite(limit) and limit > 0):
            return False
        ended, agent = run.get("ended_at"), run.get("agent_seconds")
        if ended is None:
            return agent is None or _finite(agent)
        return _finite(ended) and ended >= started and _finite(agent)

    def write(self, runs: list[dict], now: float) -> None:
        """Replace the file whole with the runs that may still count. Call it under the lock."""
        data = (json.dumps({"version": GUARD_VERSION, "note": GUARD_NOTE, "runs": _inside(runs, now)},
                           indent=2, allow_nan=False) + "\n").encode("utf-8")
        tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        try:
            tmp.unlink(missing_ok=True)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.fchmod(fd, 0o600)
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view):]
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(tmp, self.path)
            folder = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(folder)
            finally:
                os.close(folder)
        except OSError as err:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise GuardError(self.path, f"cannot be written ({err.strerror})", WRITE_ADVICE) from None


def end_guard_run(guard: Guard, entry: dict, ended_at: float, agent_seconds: float) -> tuple[list[dict], str | None]:
    """Give the run its end in the guard file. When that fails the run stays counted at its whole possible
    duration, and the returned problem stops the batch."""
    # A clock set back during the run must not write an end before the start.
    closed = {**entry, "ended_at": max(float(ended_at), float(entry["started_at"])),
              "agent_seconds": round(float(agent_seconds), 1)}
    try:
        with guard.locked():
            runs = [r for r in guard.read() if r.get("id") != entry["id"]] + [closed]
            guard.write(runs, ended_at)
        return runs, None
    except GuardError as err:
        return [entry], err.saying(f"The end of the {entry['language']} run was not recorded, so it stays counted "
                                   "at its whole time limit; the batch stops.")


class Stopped(KeyboardInterrupt):
    """SIGTERM or a hang-up (a closed terminal or a dropped session), handled like Ctrl-C."""

    def __init__(self, signum: int):
        super().__init__(f"stopped by signal {signum}")
        self.signum = signum


class SignalGate:
    """The stop signals of one batch: SIGINT, SIGTERM and hang-up.

    The first signal begins the stop. From then on, and inside the sections that must not be cut (Harbor's
    start, the containers step and the run-folder scan, the guard's entries, the summary and the final scans),
    further signals are held: a second or third signal can never cut the stop short. A signal held in such a
    section while no stop has begun begins the stop once the section is over."""

    SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

    def __init__(self):
        self.depth, self.stopping, self.held, self.previous = 0, False, [], {}
        self.notices: list[str] = []  # what the handler has to say, printed only where it cannot delay a stop
        self.failures: list[str] = []  # the steps of the stop and the cleanup that failed, for the report
        # Messages that could not be printed: they cannot be reported by printing, so they are kept in the
        # batch summary, and listed when the batch ends with an error for another reason. They fail nothing.
        self.unprinted: list[dict] = []

    def install(self) -> None:
        if threading.current_thread() is threading.main_thread():
            self.previous = {sig: signal.signal(sig, self._handle) for sig in self.SIGNALS}

    def restore(self) -> None:
        for sig, handler in self.previous.items():
            signal.signal(sig, handler)
        self.previous = {}

    def _handle(self, signum, frame) -> None:
        # No input or output here: the handler only records, so nothing it does can stand before the stop.
        name = signal.Signals(signum).name
        if self.stopping:
            self.held.append(signum)
            self.notices.append(f"pilot: {name} held: {STOPPING}")
            return
        if self.depth:
            self.held.append(signum)
            self.notices.append(f"pilot: {name} held until the current step is done; then {STOPPING}")
            return
        self.stopping = True
        self.notices.append(f"pilot: {name} received: {STOPPING}; further stop signals are held until then")
        raise Stopped(signum)

    def flush_notices(self) -> None:
        while self.notices:
            _say(self.notices.pop(0))

    def step(self, what: str, action: Callable[[], object]) -> tuple[bool, object]:
        """One step of the stop or the cleanup: a failure is noted for the report and never skips the next step."""
        try:
            return True, action()
        except Exception as err:
            self.failures.append(f"{what} failed ({type(err).__name__}: {err})")
            return False, err

    def stop_begun(self) -> None:
        self.stopping = True

    def enter(self) -> None:
        self.depth += 1

    def leave(self) -> None:
        self.depth = max(0, self.depth - 1)

    @contextmanager
    def holding(self):
        self.enter()
        try:
            yield
        finally:
            self.leave()

    def raise_held(self) -> None:
        if self.held and not self.stopping:
            self.stopping = True
            raise Stopped(self.held[0])


STOPPING = ("the pilot is stopping Harbor and will exit when the cleanup is done (Harbor's containers removed, the "
            "output scanned, the run closed in the five-hour guard), which can take up to about 15 minutes")
_gates = threading.local()
_NO_GATE = SignalGate()  # outside a batch: never installed, holds nothing


def _gate() -> SignalGate:
    return getattr(_gates, "current", None) or _NO_GATE


def close_guard_run(guard: Guard, entry: dict, ended_at: float, agent_seconds: float) -> tuple[list[dict], str | None]:
    """Give the run its end, but only once Harbor's process group is confirmed gone. Until then Harbor may
    still be going, so the entry stays open and counts the run's whole possible duration."""
    left = harbor_groups_left()
    if left:
        return [entry], (f"Harbor's process group ({', '.join(map(str, left))}) could not be confirmed gone, so the "
                         f"{entry['language']} run stays open in the five-hour guard file, counted at its whole "
                         "possible duration; the batch stops")
    return end_guard_run(guard, entry, ended_at, agent_seconds)


def _say(text: str) -> None:
    """Print to stderr. A print that fails (a hung-up terminal, a full disk behind stderr) is never raised and
    fails nothing: the message is kept for the batch summary."""
    try:
        print(text, file=sys.stderr, flush=True)
    except Exception as err:
        _gate().unprinted.append({"message": text, "error": f"{type(err).__name__}: {err}"})


def _duration(seconds: float) -> str:
    minutes = max(0, int(round(seconds / 60)))
    return f"{minutes // 60} h {minutes % 60:02d} min"


def _missing_steps(task, trial: dict, job_dir: Path) -> list[str]:
    """The task's steps with no judged result or no agent log."""
    judged = {s["step"] for s in trial["steps"] if s["reward"] is not None}
    logged = {p.parent.parent.name for p in Path(job_dir).glob("*/steps/*/agent/claude-code.txt")}
    return [s.name for s in task.steps if s.name not in judged or s.name not in logged]


def save_state(out_root: Path, windows: dict[str, dict], timestamp: str) -> None:
    Path(out_root).mkdir(parents=True, exist_ok=True)
    (Path(out_root) / STATE_FILE).write_text(
        json.dumps({"updated_by_batch": timestamp, "windows": windows}, indent=2), encoding="utf-8")


def _write_json(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _write_record(run_dir: Path, batch: Path, record: dict) -> None:
    record["record"] = str((run_dir / "record.json").relative_to(batch))
    _write_json(run_dir / "record.json", record)


def _summary_entry(record: dict) -> dict:
    keys = ("language", "status", "reason", "reward", "steps", "wall_seconds", "rate_limits", "five_hour_guard",
            "record")
    entry = {k: record.get(k) for k in keys if k in record}
    entry["steps"] = [{"step": s["step"], "reward": s["reward"]} for s in record.get("steps", [])]
    entry["rate_limits"] = {k: record["rate_limits"][k] for k in ("before", "first", "after", "unreported")
                            if k in record["rate_limits"]}
    if record.get("process_watch"):
        entry["process_watch"] = {k: record["process_watch"][k]
                                  for k in ("samples", "agent_phase_samples", "hit_samples", "clean")}
    return entry


def _run_agent_seconds(record: dict) -> float:
    """The agent time a run used, for the guard, never less than it was: the steps' agent time only when
    the run is ok and every step has one; otherwise the whole run, since a step cut short has no time."""
    times = [s.get("agent_seconds") for s in record.get("steps", [])]
    if record.get("status") == "ok" and times and all(t is not None for t in times):
        return float(sum(times))
    return float(max(sum(t for t in times if t is not None), record.get("wall_seconds") or 0.0))


def run_pilot(task_path: Path, languages: list[str], out_root: Path, token_file: Path, harbor: Path,
              claude_version: str, max_five_hour: float = DEFAULT_MAX_PERCENT, max_weekly: float = DEFAULT_MAX_PERCENT,
              wait_for_reset: bool = False, model: str | None = None, base_env: dict[str, str] | None = None,
              now: Callable[[], float] = time.time, timestamp: str | None = None,
              image_check: Callable[[str], None] = image_present, runner: Runner = run_subprocess,
              sleep: Callable[[float], None] = time.sleep, timeout: float | None = None,
              allow_hosts: Iterable[str] = DEFAULT_AGENT_HOSTS,
              max_agent_minutes_per_5h: float = DEFAULT_GUARD_MINUTES, docker=None,
              harbor_check: Callable[[Path], None] = check_harbor, process_sampler: Callable[[], bytes] = process_table,
              process_interval: float = DEFAULT_PROCESS_INTERVAL) -> dict:
    for name, value in (("five-hour", max_five_hour), ("weekly", max_weekly)):
        if not 0 < value <= 100:
            raise PilotError(f"the {name} limit must be a percent above 0 and at most 100, not {value:g}")
    if not max_agent_minutes_per_5h > 0:
        raise PilotError(f"the five-hour guard must allow some agent minutes, not {max_agent_minutes_per_5h:g}")
    task = load_task(Path(task_path))
    for lang in languages:
        if lang not in LANGUAGES or lang not in task.languages:
            raise PilotError(f"task {task.id} does not run in {lang}")
    own_limit = harbor_time_limit(task)  # a task without time limits is refused here, before anything is made
    docker = docker if docker is not None else DockerContainers()
    timeout = own_limit if timeout is None else timeout
    base = dict(os.environ if base_env is None else base_env)
    harbor = resolve_program(harbor, base.get("PATH"))  # the file checked is the file run
    harbor_check(harbor)
    problem = token_names_problem()
    if problem:
        raise PilotError(problem)
    token = read_token(token_file)
    env = child_env(base, token)
    timestamp = timestamp or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_root = Path(out_root)
    batch = out_root / timestamp
    batch.mkdir(parents=True, exist_ok=True)
    windows = load_state(out_root)
    guard = Guard(guard_path(token_file))
    summary = {"timestamp": timestamp, "task": task.id, "languages": languages, "claude_code_pinned": claude_version,
               "model": model or "agent default", "agent_hosts": list(allow_hosts), "time_limit_seconds": timeout,
               "limits": {"max_five_hour_percent": max_five_hour, "max_weekly_percent": max_weekly,
                          "wait_for_reset": wait_for_reset,
                          "five_hour_guard": {"max_agent_minutes": max_agent_minutes_per_5h, "note": GUARD_NOTE}},
               "runs": []}
    stopped: str | None = None
    gate, outer_gate = SignalGate(), getattr(_gates, "current", None)
    _gates.current = gate
    in_flight: BaseException | None = None
    gate.install()
    try:
        for lang in languages:
            before = json.loads(json.dumps(windows))
            entry: dict | None = None
            waits, announced = 0, None
            while stopped is None and entry is None:
                # Deciding and entering the start is one step under the guard's lock, on the file as it is now.
                with gate.holding(), guard.locked():
                    runs = guard.read()
                    decision = start_decision(windows, runs, max_five_hour, max_weekly, max_agent_minutes_per_5h,
                                              now())
                    if decision.start:
                        left = docker.leftovers(task_trial_prefix(task.id))  # every language of the task
                        if left:
                            stopped = ("containers of an earlier run of this task are still in Docker ("
                                       + ", ".join(left) + "); not started until they are removed")
                            break
                        minutes_before = agent_minutes(runs, now())
                        entry = {"id": uuid.uuid4().hex, "batch": timestamp, "language": lang, "pid": os.getpid(),
                                 "started_at": now(), "max_seconds": open_run_seconds(task, timeout),
                                 "ended_at": None, "agent_seconds": None}
                        guard.write(runs + [entry], now())
                        break
                gate.raise_held()  # nothing was entered: a signal held meanwhile stops the batch before any wait
                if wait_for_reset and decision.wait_until and waits < MAX_WAITS:
                    target = decision.wait_until + RESET_MARGIN_SECONDS
                    if target != announced:
                        announced = target
                        _say(f"pilot: {lang}: waiting until {utc_text(target)} ({_duration(target - now())}), reading "
                             f"the guard file again every {WAIT_STEP_SECONDS / 60:g} minutes, because {decision.reason}")
                    sleep(max(0.0, min(target - now(), WAIT_STEP_SECONDS)))
                    if now() >= target:
                        waits += 1
                    continue
                when = (f"; it clears at {utc_text(decision.wait_until)}" if decision.wait_until
                        else "; the reset time is unknown")
                stopped = (decision.reason + when + "; not started (run again after the reset, "
                           "or pass --wait-for-reset to wait for it)")
            if stopped is not None:
                record = {"language": lang, "status": "not-started", "reason": stopped, "reward": None, "steps": [],
                          "rate_limits": {"before": before, "first": {}, "after": before}}
                summary["runs"].append(_summary_entry(record))
                gate.raise_held()
                continue
            failures_before = len(gate.failures)  # counted from before the run: a step failing inside it counts
            t0 = time.monotonic()
            try:
                harbor_check(harbor)
                record = run_one(task, lang, batch, env, token, harbor, claude_version, model, before, runner,
                                 image_check, timeout, now, allow_hosts, docker, process_sampler, process_interval)
            except BaseException:
                # whatever stopped the run: nothing cuts what follows short, the guard gets the run's end (its whole
                # wall time) only once Harbor is gone, and the record is listed
                gate.stop_begun()
                with gate.holding():
                    gate.flush_notices()
                    closed, result = gate.step(f"closing the {lang} run in the five-hour guard file",
                                               lambda: close_guard_run(guard, entry, now(), time.monotonic() - t0))
                    report_to(sys.exc_info()[1], _record_note(batch, lang, summary))
                    if closed and result[1]:
                        report_to(sys.exc_info()[1], result[1])
                raise
            with gate.holding():
                closed, result = gate.step(f"closing the {lang} run in the five-hour guard file",
                                           lambda: close_guard_run(guard, entry, now(), _run_agent_seconds(record)))
                runs_after, problem = result if closed else ([entry], None)
                problems = [problem] if problem else []
                windows = {**windows, **record["rate_limits"]["after"]}
                try:
                    save_state(out_root, windows, timestamp)
                except OSError as err:
                    problems.append(f"the state file could not be written ({err.strerror or err}); the batch stops")
                record["five_hour_guard"] = {"note": GUARD_NOTE, "window_hours": 5,
                                             "limit_minutes": max_agent_minutes_per_5h,
                                             "minutes_before": round(minutes_before, 1),
                                             "minutes_after": round(agent_minutes(runs_after, now()), 1)}
                # the finished run is listed before anything else can stop the batch
                gate.step(f"writing the {lang} record", lambda: _write_record(batch / lang, batch, record))
                summary["runs"].append(_summary_entry(record))
                gate.step("writing the batch summary", lambda: _write_json(batch / "summary.json", summary))
            if len(gate.failures) > failures_before:
                problems.append("a step after the run failed (see below); the batch stops")
            if problems:
                raise PilotError("; ".join(problems))
            if record["status"] == "timeout":
                stopped = (f"the {lang} run hit the time limit of {timeout:g} s; Harbor was stopped and its "
                           "containers removed; later languages were not started")
            gate.raise_held()
        gate.enter()  # from the end of the last run, the summary and the final scans are never cut short
    except BaseException as err:
        gate.stop_begun()
        in_flight = err
        raise
    finally:
        gate.enter()  # the summary and the final scans are never cut short
        try:
            gate.flush_notices()
            if gate.unprinted:
                summary["unprinted_messages"] = [{k: mask(v, token) for k, v in m.items()} for m in gate.unprinted]
            summary_written, _ = gate.step("writing the batch summary",
                                           lambda: _write_json(batch / "summary.json", summary))
            # Last, whatever happened: everything the batch left behind, the records, the summary, the state and
            # the guard file. Every scan runs, and every failure is reported together.
            failures = []
            for root, where in ((batch, "in the batch folder"), (out_root / STATE_FILE, "in the state file"),
                                (guard.path, "in the five-hour guard file")):
                scanned, scan = gate.step(f"the scan {where}", lambda root=root: check_for_token(root, token))
                if not scanned:
                    failures.append(f"the scan {where} itself failed, so the token could not be ruled out there")
                elif not scan.clean:
                    failures.append(scan.message(where))
            steps_failed = ("steps of the stop or the cleanup that failed, each without skipping the others: "
                            + mask("; ".join(gate.failures), token)) if gate.failures else ""
            if failures:
                if in_flight is not None:
                    said = "; ".join([f"{type(in_flight).__name__}: {in_flight}", *getattr(in_flight, "__notes__", [])])
                    failures.append("the batch had already stopped: " + mask(said, token))
                if steps_failed:
                    failures.append(steps_failed)
                if gate.unprinted:
                    failures.append(f"{len(gate.unprinted)} message(s) could not be printed; the batch summary keeps them")
                raise TokenLeak("; ".join(failures))
            left = harbor_groups_left()
            if left:
                scan_note = (f"Harbor's process group ({', '.join(map(str, left))}) could not be confirmed gone, so its "
                             "run stays open in the five-hour guard file; the scans of the batch folder, the state file "
                             "and the guard file found no token, but Harbor may still be running")
            else:
                scan_note = "the batch folder, the state file and the guard file were scanned for the token: clean"
            report_to(in_flight, scan_note)
            if steps_failed:
                report_to(in_flight, steps_failed)
            if gate.unprinted:
                report_to(in_flight, f"{len(gate.unprinted)} message(s) could not be printed "
                                     f"({gate.unprinted[0]['error']}); the batch summary keeps them")
            if in_flight is None and (steps_failed or not summary_written):
                stop = PilotError("the batch ended, but steps of the cleanup failed; the details follow")
                stop.add_note(scan_note)
                stop.add_note(steps_failed)
                raise stop
        finally:
            gate.restore()
            _gates.current = outer_gate
    if gate.held:  # a stop signal came while the last steps were held: the batch is done, now stop
        stop = Stopped(gate.held[0])
        stop.add_note("the batch had finished; the batch folder, the state file and the guard file were scanned "
                      "for the token: clean")
        raise stop
    return summary


def open_run_seconds(task, timeout: float) -> float:
    """What a run with no recorded end counts: the longest time Harbor could still run without the pilot, which
    is the larger of the pilot's time limit and the task's own limits as Harbor applies them (a pilot that
    died no longer enforces its own), plus the time Harbor is given to stop."""
    return max(float(timeout), harbor_time_limit(task)) + STOP_GRACE_SECONDS + TERM_GRACE_SECONDS


def report_to(err: BaseException | None, note: str) -> None:
    """Attach what happened to whatever stopped the batch, so the command line reports it instead of assuming it."""
    if err is not None:
        err.add_note(note)


def _record_note(batch: Path, lang: str, summary: dict) -> str:
    """What the record of a run that did not finish says, and list it in the summary."""
    path = batch / lang / "record.json"
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        summary["runs"].append(_summary_entry(record))
    except Exception:
        summary["runs"].append({"language": lang, "status": "no-record", "steps": [],
                                "reason": "the run stopped and its record could not be written or read"})
        return f"{lang}: no record was written"
    scan = record.get("leak_scan") or {}
    return (f"{lang}: {record.get('status')}; containers left: {', '.join(record.get('containers_left') or []) or 'none'}"
            f"; run folder scan: {'clean' if scan.get('clean') else 'not clean, see the record'}"
            f"; record: {path.relative_to(batch.parent)}")


def run_one(task, lang: str, batch: Path, env: dict[str, str], token: str, harbor: Path, claude_version: str,
            model: str | None, before: dict, runner: Runner, image_check: Callable[[str], None], timeout: float,
            now: Callable[[], float], allow_hosts: Iterable[str] = DEFAULT_AGENT_HOSTS, docker=None,
            process_sampler: Callable[[], bytes] = process_table,
            process_interval: float = DEFAULT_PROCESS_INTERVAL) -> dict:
    docker = docker if docker is not None else DockerContainers()
    _gate().raise_held()  # a signal held while the start was entered stops the run before Harbor starts
    run_dir = batch / lang
    run_dir.mkdir(parents=True, exist_ok=True)
    image = LANGUAGES[lang].image
    image_check(image)
    task_dir = to_harbor(task, lang, run_dir / "tasks", image)
    problems = verifier_env_problems(task_dir)
    if problems:
        raise PilotError("refusing to run: " + "; ".join(problems))
    jobs_dir = run_dir / "jobs"
    job_name = f"pilot-{lang}-{batch.name}"
    job_dir = jobs_dir / job_name
    cmd = harbor_command(harbor, task_dir, jobs_dir, job_name, claude_version, model, allow_hosts=allow_hosts)
    record: dict = {"language": lang, "task": task.id, "image": image, "harbor_job": str(job_dir),
                    "harbor_returncode": None, "wall_seconds": None, "time_limit_seconds": timeout,
                    "claude_code_version": {"pinned": claude_version, "observed": None},
                    "model": model, "usage": None, "steps": [], "reward": None, "error": None, "status": None,
                    "leak_scan": None, "process_watch": None, "containers_left": [], "verifier_env_problems": [],
                    "rate_limits": {"before": before, "first": {}, "after": {}, "unreported": list(REGULATED_WINDOWS),
                                    "events": []}}
    started = time.monotonic()
    finished = False
    # The watch kills sighted processes of Harbor's group itself, and has the runner stop Harbor (one stop owns the
    # group): the runner's stop path, signals held, every step through the step helper, reported like any failure.
    request = StopRequest()
    watch = ProcessTableWatch(token, process_sampler, process_interval, stop=request.ask)
    request.sent = watch.stop_signals  # every stop of the group adds its signals to the watch's list, from the start

    def hand_over(proc: subprocess.Popen) -> StopRequest:
        watch.track(proc)
        return request

    def frame_stops(reason: str) -> None:
        # a line of the frame was crossed: Harbor's group is stopped by the runner's own stop path, as for the watch
        request.begun_by(f"the frame ({reason})")
        request.asked.set()

    # The pilot is the frame's one named exception: Harbor starts its containers through compose, from the fixed
    # file the converter writes, and they carry no mark of the frame. The frame's batch gives the run the lock, the
    # readings with the stop, the removal of Harbor's containers below while the lock is still held, and giving
    # space back at its end.
    held = contextlib.ExitStack()
    try:
        # Harbor starts only when the token is on no command line, and is stopped as soon as it is on one.
        with watch:
            if watch.clean:
                # a signal while the batch opens is held, so that the run holds the batch's end before any stop
                with _gate().holding():
                    held.enter_context(frame.batch(on_stop=frame_stops)).made()
                _gate().raise_held()  # a signal held meanwhile stops the run before Harbor starts
                record["harbor_returncode"] = runner(cmd, env, run_dir / "harbor.log", timeout, on_start=hand_over)
        finished = True
    finally:
        _gate().enter()  # the containers step, the scan and the record are never cut short
        _gate().flush_notices()
        watch.note_runner_stop(request.by, request.errors)  # what began any stop of the group, and its refusals
        record["wall_seconds"] = round(time.monotonic() - started, 1)
        if job_dir.is_dir():
            # Harbor may have left this run's containers running, cut short or not: remove them first, so
            # nothing keeps writing into the output or using the subscription, and the scan sees the final output.
            removed, result = _gate().step(f"the containers step of the {lang} run",
                                           lambda: remove_run_containers(docker, job_dir))
            if not removed:
                record["containers_left"] = [mask(f"could not check: {type(result).__name__}: {result}", token)]
            else:
                record["containers_left"] = result
                if result:  # containers that stay are reported with the other failures, record or not
                    _gate().failures.append(f"the containers of the {lang} run are still in Docker: "
                                            + ", ".join(result))
        _gate().step(f"the end of the frame's batch of the {lang} run", held.close)
        scanned, scan = _gate().step(f"the scan of the {lang} run folder", lambda: check_for_token(run_dir, token))
        if not scanned:  # a scan that could not run rules nothing out: it counts as a failed scan
            scan = LeakScan([], ["the whole run folder (the scan itself failed)"])
        record["leak_scan"] = scan.as_dict()
        record["process_watch"] = watch.record()
        try:
            record["process_watch"]["agent_phase_samples"] = watch.count_within(agent_windows(job_dir))
        except Exception as err:  # only a count; never in the way of the scan's verdict
            record["process_watch"]["agent_phase_samples"] = None
            record["process_watch"]["count_error"] = mask(f"{type(err).__name__}: {err}", token)
        if not scan.clean:
            record["status"] = "token-leak" if scan.hits else "leak-scan-failed"
        elif watch.hit_samples:
            record["status"] = "token-in-process-table"
        elif not watch.clean:
            record["status"] = "process-watch-failed"
        elif not finished:
            record["status"] = "interrupted"
        if record["status"]:
            _gate().step(f"writing the {lang} record", lambda: _write_record(run_dir, batch, record))
        if not scan.clean:
            raise TokenLeak(scan.message(f"in the {lang} run folder"))
        left = (f"; containers still in Docker: {', '.join(record['containers_left'])}"
                if record["containers_left"] else "")
        if watch.hit_samples:
            raise TokenLeak(f"the token was in the command line of process(es) {watch.hit_pids} in "
                            f"{watch.hit_samples} of {len(watch.times)} process-table samples of the {lang} run; "
                            f"{watch.outcome()}{left}")
        if not watch.clean:
            raise PilotError(f"the process-table check of the {lang} run failed ({watch.error}); "
                             f"{watch.outcome()}{left}")

    returncode = record["harbor_returncode"]
    status = "ok" if returncode == 0 else "timeout" if returncode == TIMEOUT_RETURNCODE else "harbor-failed"
    try:
        trial = read_trial(job_dir)
        agent = read_agent_output(job_dir, [s.name for s in task.steps])
    except Exception as err:  # anything in Harbor's output this runner cannot read
        if status == "ok":
            status = "no-result"
        record["error"] = mask(f"{type(err).__name__}: {err}", token)
    else:
        record.update(steps=trial["steps"], reward=trial["reward"], error=trial["error"], trial=trial["trial"],
                      harbor_wall_seconds=trial["harbor_wall_seconds"], usage=agent["usage"],
                      model=model or agent["model"], agent_errors=agent["errors"])
        record["claude_code_version"]["observed"] = agent["claude_code_version"]
        record["rate_limits"] = {"before": before, "first": first_windows(agent["rate_limit_infos"]),
                                 "after": latest_windows(agent["rate_limit_infos"]),
                                 "unreported": unreported_windows(latest_windows(agent["rate_limit_infos"])),
                                 "events": agent["rate_limit_infos"]}
        record["missing_steps"] = _missing_steps(task, trial, job_dir)
        if status == "ok" and (not trial["steps"] or record["missing_steps"]):
            status = "incomplete"
        if status in ("ok", "incomplete"):
            # Harbor judges a step even when the agent's command failed, so a reward alone proves nothing.
            if any(s["error"] for s in trial["steps"]) or agent["errors"]:
                status = "agent-error"
            elif trial["error"]:
                status = "trial-error"  # outside the agent, for example the judge's own time limit
    record["verifier_env_problems"] = verifier_env_problems(task_dir, job_dir) if job_dir.is_dir() else []
    if record["verifier_env_problems"]:
        status = "verifier-env"
    record["status"] = status
    _gate().step(f"writing the {lang} record", lambda: _write_record(run_dir, batch, record))
    _gate().leave()
    if record["containers_left"]:
        raise PilotError(f"the {lang} run was stopped but its containers are still in Docker ("
                         + ", ".join(record["containers_left"]) + "); not starting anything else")
    _gate().raise_held()
    return record


# --- command line ---------------------------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("task", type=Path)
    p.add_argument("--lang", action="append", required=True, help="language to run; repeat for several, run in the order given")
    p.add_argument("--max-five-hour", type=float, default=DEFAULT_MAX_PERCENT,
                   help="do not start when the last known five-hour utilization is at or above this percent (default 50)")
    p.add_argument("--max-weekly", type=float, default=DEFAULT_MAX_PERCENT,
                   help="the same for the weekly windows (default 50)")
    p.add_argument("--max-agent-minutes-per-5h", type=float, default=DEFAULT_GUARD_MINUTES,
                   help="five-hour guard: do not start when this runner's agents worked this many minutes or more "
                        "in runs that ended in the last five hours, a run with no recorded end counting its whole time "
                        "limit (default 30); a guard, not a measurement of the account; its state is a locked file "
                        "in ~/.dodam, shared by every pilot this user runs")
    p.add_argument("--wait-for-reset", action="store_true", help="wait for the window to reset instead of stopping")
    p.add_argument("--token-file", type=Path, default=DEFAULT_TOKEN_FILE)
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    p.add_argument("--harbor", type=Path, default=DEFAULT_HARBOR)
    p.add_argument("--claude-version", help="Claude Code version to pin (default: the host's `claude --version`)")
    p.add_argument("--model", help="model name for the agent (default: the CLI's own default)")
    p.add_argument("--timeout-sec", type=float,
                   help="stop Harbor after this many seconds (default: above the task's own agent and judge limits)")
    p.add_argument("--agent-host", action="append",
                   help="host the agent may reach while it works; repeat for several (default: api.anthropic.com)")
    args = p.parse_args(argv)
    try:
        summary = run_pilot(args.task, args.lang, args.out, args.token_file.expanduser(), args.harbor,
                            args.claude_version or host_claude_version(), args.max_five_hour, args.max_weekly,
                            args.wait_for_reset, args.model, timeout=args.timeout_sec,
                            allow_hosts=args.agent_host or DEFAULT_AGENT_HOSTS,
                            max_agent_minutes_per_5h=args.max_agent_minutes_per_5h)
    except TokenLeak as err:
        _say(f"TOKEN LEAK CHECK FAILED: {err}")
        for note in getattr(err, "__notes__", []):
            _say(f"  {note}")
        return 3
    except PilotError as err:
        _say(f"pilot: {err}")
        for note in getattr(err, "__notes__", []):
            _say(f"  {note}")
        return 2
    except KeyboardInterrupt as err:
        signum = getattr(err, "signum", None)
        try:
            print(f"pilot: stopped by {signal.Signals(signum).name}" if signum else "pilot: interrupted", file=sys.stderr)
            for note in getattr(err, "__notes__", []) or ["nothing more is known; look at the batch folder"]:
                print(f"  {note}", file=sys.stderr)
        except OSError:  # a hung-up terminal
            pass
        return 128 + signum if signum else 130
    for run in summary["runs"]:
        steps = ", ".join(f"{s['step']}={s['reward']}" for s in run["steps"])
        print(f"{run['language']}: {run['status']}" + (f" ({steps})" if steps else "") + (f" - {run['reason']}" if run.get("reason") else ""))
        if run.get("process_watch"):
            w = run["process_watch"]
            print(f"  process table: {w['samples']} samples ({w['agent_phase_samples']} while the agent worked), "
                  f"the token in {w['hit_samples']}")
        unreported = (run.get("rate_limits") or {}).get("unreported")
        if run["status"] != "not-started" and unreported:
            print(f"  note: the agent reported no utilization for {', '.join(unreported)}; there only a rejected "
                  "status and the five-hour guard can stop the next run")
    return 0 if all(r["status"] == "ok" for r in summary["runs"]) else 1


if __name__ == "__main__":
    sys.exit(main())

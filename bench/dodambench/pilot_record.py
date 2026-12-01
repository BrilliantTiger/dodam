"""The measured values of pilot runs, taken out of the pilot's records for the repository.

A pilot record holds what a run measured next to local details: folder paths, trial names, the command of the
process watch. This script copies the measured values only, field by field. Nothing is copied whole, every
piece of text must have a plain shape (a language key, a version, a model name, a test name), and the result
is refused if any text in it looks like a path or carries one of the local names given to `problems`.

Starts of the same day that are not counted among the runs are written too, apart from them, so that the
file accounts for everything that was started. A record made by an earlier runner lacks what that runner did
not yet do (a watch of the process table, the guard, a first reading); such a value is written as null,
which means "not recorded", never as a zero.

Usage: python -m dodambench.pilot_record <batch folder> [...] [--not-counted <batch folder> ...] --out <file.json>
"""
from __future__ import annotations

import argparse
import getpass
import json
import re
import socket
import sys
import tomllib
from pathlib import Path
from typing import Iterable

from dodambench.languages import LANGUAGES
from dodambench.places import disagreement
from dodambench.private_leak import ID_WORD

SCHEMA = 2
STATUSES = ("ok", "failed", "stopped", "skipped")
WINDOWS = ("five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet")
PLAIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._:+#-]{0,79}")
VERSION = re.compile(r"[0-9]+(\.[0-9]+){1,3}")
MODEL = re.compile(r"[a-z][a-z0-9.-]{1,60}")
NAME = re.compile(r"[a-z][a-z0-9_-]{0,99}")
CHECK = re.compile(r"[a-z][a-z0-9_-]{0,99}(\.py)?")  # a hidden test, or the file of tests an earlier judge named
STAMP = re.compile(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z")
# What a judge said about a failed check, kept only when it is one plain sentence about one request.
SAID = re.compile(r"[A-Za-z]+: [A-Z]+ /[A-Za-z0-9._-]+ [a-z ]{1,60}")
PATH_LIKE = re.compile(r"(^|[\s\"'=:(])(/|~|[A-Za-z]:\\)[^\s]*[/\\]|\\|@")


class RecordError(Exception):
    pass


def _number(value, what: str):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RecordError(f"{what} is not a number")
    return value


def _number_or_none(value, what: str):
    return None if value is None else _number(value, what)


def _text(value, shape: re.Pattern, what: str) -> str:
    if not isinstance(value, str) or not shape.fullmatch(value):
        raise RecordError(f"{what} does not have the expected plain shape")
    return value


def _one_of(value, allowed: Iterable[str], what: str) -> str:
    if value not in tuple(allowed):
        raise RecordError(f"{what} is not one of the known values")
    return value


def _count(value, what: str) -> int:
    if not isinstance(value, list):
        raise RecordError(f"{what} is not a list")
    return len(value)


def utc_time(stamp: str) -> str:
    """20261117T080556Z -> 2026-11-17T08:05:56Z."""
    m = STAMP.fullmatch(stamp) if isinstance(stamp, str) else None
    if not m:
        raise RecordError("a batch timestamp does not have the shape of a UTC time")
    y, mo, d, h, mi, s = m.groups()
    return f"{y}-{mo}-{d}T{h}:{mi}:{s}Z"


def _window(windows, name: str, what: str):
    """The weekly figure of one reading: percent and status, or None when the reading has no such window.
    A reading may name the window without a figure; its percent is then None."""
    entry = (windows or {}).get(name)
    if not isinstance(entry, dict):
        return None
    return {"percent": _number_or_none(entry.get("utilization_pct"), f"{what} percent"),
            "status": _text(entry.get("status"), NAME, f"{what} status")}


def _error_kind(error, what: str):
    """The kind of an error (the name before the colon), never its text: the text may hold a command or a path."""
    if error is None:
        return None
    kind = str(error).split(":", 1)[0]
    return kind if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,59}", kind) else "error"


def limit_readings(run_dir: Path | None, step: str):
    """Where in a step the agent reported its limits: for each report, how many of the step's replies of the
    model came before it. None when the step's output is not there to be read."""
    if run_dir is None:
        return None
    found = sorted(run_dir.glob(f"jobs/*/*/steps/{step}/agent/claude-code.txt"))
    if len(found) != 1:
        return None
    replies, readings = 0, []
    for line in found[0].read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            kind = json.loads(line).get("type")
        except ValueError:
            continue
        if kind == "assistant":
            replies += 1
        elif kind == "rate_limit_event":
            readings.append(replies)
    return {"replies": replies, "replies_before_each_reading": readings}


def _step(step: dict, what: str, run_dir: Path | None = None) -> dict:
    rewards = step.get("rewards") or {}
    return {
        "step": _text(step.get("step"), NAME, f"{what} name"),
        "reward": _number_or_none(step.get("reward"), f"{what} reward"),
        "agent_seconds": _number_or_none(step.get("agent_seconds"), f"{what} agent time"),
        "judge_seconds": _number_or_none(step.get("verifier_seconds"), f"{what} judge time"),
        "error": _error_kind(step.get("error"), f"{what} error"),
        "limit_readings": limit_readings(run_dir, step.get("step")) if isinstance(step.get("step"), str) else None,
        "judgement": {_text(k, NAME, f"{what} judgement name"): _number(v, f"{what} judgement {k}")
                      for k, v in sorted(rewards.items())},
    }


def failed_checks(run_dir: Path, steps: list[str]) -> list[dict] | None:
    """The hidden tests a run failed, by name, from the judge's own details; None when a step has no details."""
    out = []
    for step in steps:
        found = sorted(run_dir.glob(f"jobs/*/*/steps/{step}/verifier/details.json"))
        if len(found) != 1:
            return None
        details = json.loads(found[0].read_text(encoding="utf-8"))
        for test in details.get("tests", []):
            if test.get("outcome") == "passed":
                continue
            first = str(test.get("message") or "").splitlines()[0:1]
            said = first[0] if first and SAID.fullmatch(first[0]) else None
            out.append({"judged_at": step,
                        "name": _text(test.get("name"), CHECK, "a failed check's name"),
                        "kind": _text(test.get("kind"), NAME, "a failed check's kind"),
                        "from_step": _text(test.get("step"), NAME, "a failed check's step"),
                        "weakness": None if test.get("weakness") is None
                        else _text(test.get("weakness"), NAME, "a failed check's weakness"),
                        "outcome": _text(test.get("outcome"), NAME, "a failed check's outcome"),
                        "judge_said": said})
    return out


def measured(record: dict, batch_started: str, run_dir: Path | None = None) -> dict:
    """The measured values of one run. Every field is copied by name; nothing else of the record is kept."""
    lang = _one_of(record.get("language"), LANGUAGES, "the language")
    usage = record.get("usage") or {}
    limits = record.get("rate_limits") or {}
    guard = record.get("five_hour_guard")
    watch = record.get("process_watch")
    scan = record.get("leak_scan") or {}
    version = record.get("claude_code_version") or {}
    steps = [_step(s, f"{lang} step", run_dir) for s in record.get("steps", [])]
    events = limits.get("events")

    def count_or_none(key: str, what: str):
        return _count(record[key], what) if key in record and record[key] is not None else None
    out = {
        "language": lang,
        "batch_started_utc": utc_time(batch_started),
        "status": _one_of(record.get("status"), STATUSES, f"{lang} status"),
        "reward": _number_or_none(record.get("reward"), f"{lang} reward"),
        "harbor_returncode": _number_or_none(record.get("harbor_returncode"), f"{lang} return code"),
        "steps": steps,
        "failed_checks": failed_checks(run_dir, [s["step"] for s in steps]) if run_dir else None,
        "wall_seconds": _number(record.get("wall_seconds"), f"{lang} wall time"),
        "harbor_wall_seconds": _number_or_none(record.get("harbor_wall_seconds"), f"{lang} Harbor wall time"),
        "time_limit_seconds": _number_or_none(record.get("time_limit_seconds"), f"{lang} time limit"),
        "turns": _number_or_none(usage.get("num_turns"), f"{lang} turns"),
        "tokens": {name: _number_or_none(usage.get(name), f"{lang} {name} tokens")
                   for name in ("input", "cache_read", "cache_creation", "output")},
        "cost_usd_as_the_cli_counts_it": _number_or_none(usage.get("cost_usd"), f"{lang} cost"),
        "claude_code": {"pinned": _text(version.get("pinned"), VERSION, f"{lang} pinned version"),
                        "observed": _text(version.get("observed"), VERSION, f"{lang} observed version")},
        "model": _text(record.get("model"), MODEL, f"{lang} model"),
        "weekly": {when: _window(limits.get(when), "seven_day", f"{lang} weekly figure {when}")
                   for when in ("before", "first", "after")},
        "windows_not_reported": None if "unreported" not in limits
        else [_one_of(w, WINDOWS, f"{lang} unreported window") for w in limits["unreported"]],
        "limit_events": None if events is None else len(events),
        "limit_events_using_extra_usage": None if events is None
        else sum(1 for e in events if isinstance(e, dict) and e.get("isUsingOverage")),
        "guard": None if not isinstance(guard, dict) else {
            "window_hours": _number(guard.get("window_hours"), f"{lang} guard window"),
            "limit_minutes": _number(guard.get("limit_minutes"), f"{lang} guard limit"),
            "minutes_before": _number(guard.get("minutes_before"), f"{lang} guard minutes before"),
            "minutes_after": _number(guard.get("minutes_after"), f"{lang} guard minutes after")},
        "process_watch": None if not isinstance(watch, dict) else {
            "interval_seconds": _number(watch.get("interval_seconds"), f"{lang} watch interval"),
            "readings": _number(watch.get("samples"), f"{lang} readings"),
            "readings_while_the_agent_worked": _number(watch.get("agent_phase_samples"), f"{lang} agent readings"),
            "readings_with_the_token": _number(watch.get("hit_samples"), f"{lang} readings with the token"),
            "readings_with_the_token_after_the_end": _number_or_none(watch.get("hits_after_end"),
                                                                     f"{lang} readings after the end"),
            "processes_with_the_token": _count(watch.get("hit_pids"), f"{lang} processes with the token"),
            "clean": bool(watch.get("clean")),
            "stopped_harbor": bool(watch.get("stopped_harbor")),
            "error": watch.get("error") is not None,
        },
        "leak_scan": {"clean": bool(scan.get("clean")),
                      "hits": _count(scan.get("hits"), f"{lang} leak hits"),
                      "unchecked": None if "unchecked" not in scan
                      else _count(scan["unchecked"], f"{lang} unchecked files")},
        "containers_left": count_or_none("containers_left", f"{lang} containers left"),
        "judge_environment_problems": count_or_none("verifier_env_problems", f"{lang} judge problems"),
        "agent_errors": count_or_none("agent_errors", f"{lang} agent errors"),
        "missing_steps": count_or_none("missing_steps", f"{lang} missing steps"),
        "run_error": record.get("error") is not None,
    }
    return out


def read_batch(batch_dir: Path) -> tuple[dict, list[dict]]:
    """One batch folder: what the batch was started with, and the measured values of each of its runs."""
    summary = json.loads((batch_dir / "summary.json").read_text(encoding="utf-8"))
    stamp = summary.get("timestamp")
    limits = summary.get("limits") or {}
    languages = [_one_of(lang, LANGUAGES, "a batch language") for lang in summary.get("languages", [])]
    batch = {
        "started_utc": utc_time(stamp),
        "task": _text(summary.get("task"), NAME, "the task"),
        "languages": languages,
        "claude_code_pinned": _text(summary.get("claude_code_pinned"), VERSION, "the pinned version"),
        "model_asked_for": _text(summary.get("model"), PLAIN, "the model asked for"),
        "stop_at_weekly_percent": _number(limits.get("max_weekly_percent"), "the weekly stop"),
        "stop_at_five_hour_percent": _number(limits.get("max_five_hour_percent"), "the five-hour stop"),
        "guard_agent_minutes_per_five_hours": _number_or_none(
            (limits.get("five_hour_guard") or {}).get("max_agent_minutes"), "the guard's limit"),
    }
    runs = []
    for lang in languages:
        run_dir = batch_dir / lang
        record = json.loads((run_dir / "record.json").read_text(encoding="utf-8"))
        if record.get("task") != batch["task"]:
            raise RecordError(f"the {lang} record is for another task than its batch")
        runs.append(measured(record, stamp, run_dir))
    return batch, runs


def collect(batch_dirs: Iterable[Path], not_counted: Iterable[Path] = ()) -> dict:
    """The data file: the batches in time order and one run per language, in the order of the language list.
    Starts that are not counted among the runs come apart from them, in time order, with their batches.
    Batches of private tasks get the private form; public and private batches never go into one file."""
    batch_dirs, not_counted = list(batch_dirs), list(not_counted)
    forms = {form_of(Path(folder)) for folder in batch_dirs + not_counted}
    if len(forms) > 1:
        raise RecordError("public and private batches never go into one record")
    if forms == {"private"}:
        data = checked_form(collect_private(batch_dirs, not_counted))
        return naming_no_task(data, task_ids(batch_dirs + not_counted))
    batches, runs, other_batches, others = [], [], [], []
    for folder in batch_dirs:
        batch, batch_runs = read_batch(Path(folder))
        batches.append(batch)
        runs.extend(batch_runs)
    for folder in not_counted:
        batch, batch_runs = read_batch(Path(folder))
        other_batches.append(batch)
        others.extend(batch_runs)
    if not runs:
        raise RecordError("no run was read")
    batches.sort(key=lambda b: b["started_utc"])
    other_batches.sort(key=lambda b: b["started_utc"])
    others.sort(key=lambda r: r["batch_started_utc"])
    if {b["started_utc"] for b in batches} & {b["started_utc"] for b in other_batches}:
        raise RecordError("a batch is given both as counted and as not counted")
    tasks = {b["task"] for b in batches + other_batches}
    if len(tasks) != 1:
        raise RecordError("the batches are for different tasks")
    seen = [r["language"] for r in runs]
    if len(set(seen)) != len(seen):
        raise RecordError("a language was run in more than one of the batches")
    order = list(LANGUAGES)
    runs.sort(key=lambda r: order.index(r["language"]))
    return {"schema": SCHEMA, "what": "measured values of pilot runs, copied field by field from the pilot's records",
            "task": tasks.pop(), "date_utc": batches[0]["started_utc"][:10], "batches": batches, "runs": runs,
            "batches_not_counted": other_batches, "starts_not_counted": others}


# --- private tasks ---------------------------------------------------------------------------------------------
# A private task is kept out of the public repository. Its full records stay in the private repository. The
# public form of a measurement of private tasks names no task, step or test and gives no label that stands for a
# task. Its leaves are the table PRIVATE_FORM, and nothing else is written. Who holds what: the tool holds that no
# other leaf is written (checked_form walks every leaf before anything is written and refuses one the table does
# not name); the tests hold each leaf's kind.
# - a leaf of the run has one value for the whole measurement: a sum or a count over all batches, a count for
#   each distinct value, or the measurement's own reading or clock (its first date; the week's reading before its
#   first run and the one after its last). Never the smallest, the largest, the first, the last or the middle of a
#   figure that belongs to a run or a batch: that would be one task's. The count of batches and the counts for
#   each distinct value take only the batches and runs of the measurement's cell, so that nothing of a left-out
#   language can be had by subtraction; two batches that started in the same second are refused, since which came
#   first would hang on the order they were given in;
# - a leaf of a cell is a sum over the tasks of that cell. A cell is a language, or the whole measurement made
#   from the runs of the published languages only, so that no left-out cell can be had by subtraction. A
#   language run by fewer than MIN_PRIVATE_TASKS tasks is left out, and the form says how many were.
# No leaf is a list, so the order of the batches and the tasks' ids change no byte.

PUBLIC_TASKS = Path(__file__).resolve().parents[1] / "tasks"
MIN_PRIVATE_TASKS = 3
FAILED_KINDS = ("functional", "boundary", "security")
BATCHES = "a sum or a count over all batches"
VALUES = "a count for each distinct value over all batches or runs"
READING = "the measurement's own reading or clock"
TASKS = "a sum or a count over the tasks of the cell"
CONSTANT = "the same text in every record"
_COUNTED_BY_VALUE = (".run.claude_code_pinned", ".run.claude_code_observed", ".run.models", ".run.model_asked_for",
                     ".run.stop_at_weekly_percent", ".run.stop_at_five_hour_percent",
                     ".run.guard_agent_minutes_per_five_hours")
_CELL_LEAVES = (
    "tasks", "runs", "statuses.ok", "statuses.failed", "statuses.stopped", "statuses.skipped", "reward_sum",
    "failed_tests.functional", "failed_tests.boundary", "failed_tests.security", "runs_without_test_details",
    "wall_seconds", "harbor_wall_seconds", "agent_seconds", "judge_seconds", "turns",
    "tokens.input", "tokens.cache_read", "tokens.cache_creation", "tokens.output", "cost_usd_as_the_cli_counts_it",
    "windows_not_reported.five_hour", "windows_not_reported.seven_day", "windows_not_reported.seven_day_opus",
    "windows_not_reported.seven_day_sonnet", "limit_events", "limit_events_using_extra_usage",
    "process_watch.runs_watched", "process_watch.readings", "process_watch.readings_with_the_token",
    "process_watch.processes_with_the_token", "process_watch.runs_not_clean",
    "leak_scan.hits", "leak_scan.unchecked", "leak_scan.runs_not_clean",
    "containers_left", "judge_environment_problems", "agent_errors", "missing_steps", "run_errors",
)
PRIVATE_FORM = {
    ".schema": CONSTANT, ".what": CONSTANT, ".visibility": CONSTANT,
    ".run.date_utc": READING, ".run.batches": BATCHES, ".run.starts_not_counted": BATCHES,
    ".run.weekly_percent_before_the_first_run": READING, ".run.weekly_percent_after_the_last_run": READING,
    ".run.cells_left_out": BATCHES,
    **{f"{leaf}.*": VALUES for leaf in _COUNTED_BY_VALUE},
    **{f".cells.*.{leaf}": TASKS for leaf in _CELL_LEAVES},
}
# What a key may be where the table says "*", as a pattern of the whole key. The tool holds every such key to it
# before it writes; a key of another kind stops the record. A value that was not given is counted under
# NOT_GIVEN, and the pilot writes "agent default" as the model asked for when none was asked for.
NOT_GIVEN = "not recorded"
CELL_KEY = re.compile("|".join(re.escape(key) for key in ("measurement", *LANGUAGES)))  # a language, or the whole
VERSION_KEY = re.compile(rf"(?:{VERSION.pattern})|{NOT_GIVEN}")
MODEL_KEY = re.compile(rf"(?:{MODEL.pattern})|agent default|{NOT_GIVEN}")
NUMBER_KEY = re.compile(rf"-?[0-9]+(?:\.[0-9]+)?(?:e[+-][0-9]+)?|{NOT_GIVEN}")
PRIVATE_FORM_KEYS = {
    ".cells.*": CELL_KEY,
    ".run.claude_code_pinned.*": VERSION_KEY, ".run.claude_code_observed.*": VERSION_KEY,
    ".run.models.*": MODEL_KEY, ".run.model_asked_for.*": MODEL_KEY,
    ".run.stop_at_weekly_percent.*": NUMBER_KEY, ".run.stop_at_five_hour_percent.*": NUMBER_KEY,
    ".run.guard_agent_minutes_per_five_hours.*": NUMBER_KEY,
}
NOT_OF_ITS_KIND = "a key of the leaf {} of the public form is not of the kind its table gives; nothing was written"
NAMES_A_TASK = "the public form names a task it was read from; nothing was written"


_FORM_PLACES = [tuple(key.split(".")[1:]) for key in PRIVATE_FORM]
_KEY_KINDS = {tuple(key.split(".")[1:]): kind for key, kind in PRIVATE_FORM_KEYS.items()}


def _form_leaves(obj, place: tuple = ()):
    """The place of every leaf, as its keys; a list is a leaf of its own, which no line of the table names."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield from _form_leaves(value, place + (str(key),))
    elif isinstance(obj, list):
        yield place + ("[]",)
    else:
        yield place


def _lines_of(place: tuple) -> list[tuple]:
    """The lines of the table that have the place's shape, a "*" standing for any key."""
    return [line for line in _FORM_PLACES
            if len(line) == len(place) and all(a in ("*", b) for a, b in zip(line, place))]


def _of_its_kind(line: tuple, place: tuple) -> bool:
    """Whether every key of the place that stands where the line has "*" is of the kind the table gives there."""
    return all(a != "*" or bool(_KEY_KINDS.get(line[:n + 1]) and _KEY_KINDS[line[:n + 1]].fullmatch(b))
               for n, (a, b) in enumerate(zip(line, place)))


def _shown(place: tuple) -> str:
    """The place as the table writes it: a key is written only where a line of the table names it by its letters;
    every other key (a language, a model, a version, or one the table does not know) is written "*", so that a
    refusal names the place and never a key or a value taken from data."""
    shown: list[str] = []
    for n, key in enumerate(place):
        named = key == "[]" or any(len(line) > n and line[n] == key != "*" and list(line[:n]) == shown
                                   for line in _FORM_PLACES)
        shown.append(key if named else "*")
    return "." + ".".join(shown)


def checked_form(data: dict) -> dict:
    """The public form of private tasks, after every leaf was matched against the table: a leaf the table does
    not name, or a key of a kind other than the one its table gives, stops the record, and nothing is written."""
    for place in _form_leaves(data):
        lines = _lines_of(place)
        if not lines:
            raise RecordError(f"the leaf {_shown(place)} of the public form is not in its table; nothing was written")
        if not any(_of_its_kind(line, place) for line in lines):
            raise RecordError(NOT_OF_ITS_KIND.format(_shown(place)))
    return data


def task_ids(batch_dirs: Iterable[Path]) -> set[str]:
    """The id of the task of every batch given, as its summary says it."""
    ids = set()
    for folder in batch_dirs:
        task = json.loads((Path(folder) / "summary.json").read_text(encoding="utf-8")).get("task")
        if isinstance(task, str) and task:
            ids.add(task)
    return ids


def naming_no_task(data: dict, ids: set[str]) -> dict:
    """The public form, after the whole text that would be written (keys and values alike) was searched for the id
    of every task it was read from, as a word; one found stops the record, and the message does not name it."""
    text = to_text(data)
    if any(re.search(ID_WORD.format(re.escape(task)), text) for task in ids):
        raise RecordError(NAMES_A_TASK)
    return data


def is_public_task(task) -> bool:
    """A task of this repository's bench/tasks whose task.toml says it is public."""
    if not isinstance(task, str) or not NAME.fullmatch(task):
        return False
    try:
        meta = tomllib.loads((PUBLIC_TASKS / task / "task.toml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return False
    return meta.get("visibility") == "public"


def form_of(batch_dir: Path) -> str:
    """"public" or "private". A summary of this version of the pilot says its task's visibility; one from before
    the mark is private unless its task is a public task of this repository (it fails closed). The batch's
    folder is a mark too: a private batch is read only from inside a private checkout."""
    summary = json.loads((batch_dir / "summary.json").read_text(encoding="utf-8"))
    said, public = summary.get("visibility"), is_public_task(summary.get("task"))
    if "summary_schema" in summary and said is None:
        raise RecordError("a summary of this version of the pilot carries no visibility")
    if said not in (None, "public", "private"):
        raise RecordError("a batch's visibility is neither public nor private")
    if said is None:
        said = "public" if public else "private"
    refused = disagreement(said, batch_dir)
    if refused:
        raise RecordError(refused)
    if said == "public" and not public:
        raise RecordError("a batch says its task is public, but it is not a public task of this repository")
    return said


def _sum(values, places: int = 3):
    known = [v for v in values if v is not None]
    return round(sum(sorted(known)), places) if known else None


def _cell(entries: list[tuple[str, dict]]) -> dict:
    """The sums over the runs of one cell."""
    runs = [run for _, run in entries]
    steps = [step for run in runs for step in run["steps"]]
    detailed = [run["failed_checks"] for run in runs if run["failed_checks"] is not None]
    watches = [run["process_watch"] for run in runs if run["process_watch"]]
    return {
        "tasks": len({task for task, _ in entries}),
        "runs": len(runs),
        "statuses": {status: sum(run["status"] == status for run in runs) for status in STATUSES},
        "reward_sum": _sum(run["reward"] for run in runs),
        "failed_tests": {kind: sum(check["kind"] == kind for checks in detailed for check in checks)
                         for kind in FAILED_KINDS},
        "runs_without_test_details": len(runs) - len(detailed),
        "wall_seconds": _sum(run["wall_seconds"] for run in runs),
        "harbor_wall_seconds": _sum(run["harbor_wall_seconds"] for run in runs),
        "agent_seconds": _sum(step["agent_seconds"] for step in steps),
        "judge_seconds": _sum(step["judge_seconds"] for step in steps),
        "turns": _sum(run["turns"] for run in runs),
        "tokens": {name: _sum(run["tokens"][name] for run in runs)
                   for name in ("input", "cache_read", "cache_creation", "output")},
        "cost_usd_as_the_cli_counts_it": _sum((run["cost_usd_as_the_cli_counts_it"] for run in runs), 6),
        "windows_not_reported": {window: sum(window in (run["windows_not_reported"] or []) for run in runs)
                                 for window in WINDOWS},
        "limit_events": _sum(run["limit_events"] for run in runs),
        "limit_events_using_extra_usage": _sum(run["limit_events_using_extra_usage"] for run in runs),
        "process_watch": {"runs_watched": len(watches),
                          "readings": _sum(w["readings"] for w in watches),
                          "readings_with_the_token": _sum(w["readings_with_the_token"] for w in watches),
                          "processes_with_the_token": _sum(w["processes_with_the_token"] for w in watches),
                          "runs_not_clean": sum(not w["clean"] for w in watches)},
        "leak_scan": {"hits": _sum(run["leak_scan"]["hits"] for run in runs),
                      "unchecked": _sum(run["leak_scan"]["unchecked"] for run in runs),
                      "runs_not_clean": sum(not run["leak_scan"]["clean"] for run in runs)},
        "containers_left": _sum(run["containers_left"] for run in runs),
        "judge_environment_problems": _sum(run["judge_environment_problems"] for run in runs),
        "agent_errors": _sum(run["agent_errors"] for run in runs),
        "missing_steps": _sum(run["missing_steps"] for run in runs),
        "run_errors": sum(bool(run["run_error"]) for run in runs),
    }


def _by_value(values: list) -> dict:
    """How many times each distinct value was seen; a value not recorded is counted as such."""
    found: dict[str, int] = {}
    for value in values:
        key = "not recorded" if value is None else f"{value:g}" if isinstance(value, float) else str(value)
        found[key] = found.get(key, 0) + 1
    return dict(sorted(found.items()))


def _weekly(run: dict, when: str):
    reading = run["weekly"][when]
    return reading["percent"] if reading else None


def collect_private(batch_dirs: list[Path], not_counted: list[Path] = ()) -> dict:
    """The public form of a measurement of private tasks: the leaves of the run, and one cell for each language
    run by at least MIN_PRIVATE_TASKS tasks and one for the measurement made of those languages' runs."""
    batches, entries, others, other_stamps = [], [], 0, set()
    for folder in batch_dirs:
        batch, batch_runs = read_batch(Path(folder))
        batches.append((batch, batch_runs))
        entries += [(batch["task"], run) for run in batch_runs]
    for folder in not_counted:
        batch, batch_runs = read_batch(Path(folder))
        others += len(batch_runs)
        other_stamps.add(batch["started_utc"])
    if not entries:
        raise RecordError("no run was read")
    if {batch["started_utc"] for batch, _ in batches} & other_stamps:
        raise RecordError("a batch is given both as counted and as not counted")
    pairs = [(task, run["language"]) for task, run in entries]
    if len(set(pairs)) != len(pairs):
        raise RecordError("a language was run on one task in more than one of the batches")
    if len({task for task, _ in entries}) < MIN_PRIVATE_TASKS:
        raise RecordError(f"a public record of private tasks needs at least {MIN_PRIVATE_TASKS} of them in one "
                          f"measurement: with fewer, its numbers are those of one or two tasks")
    batches.sort(key=lambda b: b[0]["started_utc"])
    if len({b[0]["started_utc"] for b in batches}) < len(batches):
        raise RecordError("two batches of the measurement started in the same second, so which came first cannot "
                          "be told")
    first, last = batches[0][1], batches[-1][1]
    published = [lang for lang in LANGUAGES
                 if len({task for task, r in entries if r["language"] == lang}) >= MIN_PRIVATE_TASKS]
    ran = [lang for lang in LANGUAGES if any(r["language"] == lang for _, r in entries)]
    if not published:
        raise RecordError("no language of the measurement was run by three private tasks or more")
    # the counts over runs and batches take only those of the measurement's cell
    runs = [r for _, r in entries if r["language"] in published]
    counted = [b for b, batch_runs in batches if any(r["language"] in published for r in batch_runs)]
    run = {
        "date_utc": batches[0][0]["started_utc"][:10],
        "batches": len(counted),
        "starts_not_counted": others,
        "claude_code_pinned": _by_value([b["claude_code_pinned"] for b in counted]),
        "claude_code_observed": _by_value([r["claude_code"]["observed"] for r in runs]),
        "models": _by_value([r["model"] for r in runs]),
        "model_asked_for": _by_value([b["model_asked_for"] for b in counted]),
        "stop_at_weekly_percent": _by_value([b["stop_at_weekly_percent"] for b in counted]),
        "stop_at_five_hour_percent": _by_value([b["stop_at_five_hour_percent"] for b in counted]),
        "guard_agent_minutes_per_five_hours": _by_value([b["guard_agent_minutes_per_five_hours"] for b in counted]),
        "weekly_percent_before_the_first_run": _weekly(first[0], "before") if first else None,
        "weekly_percent_after_the_last_run": _weekly(last[-1], "after") if last else None,
    }
    run["cells_left_out"] = len(ran) - len(published)
    cells = {"measurement": _cell([(t, r) for t, r in entries if r["language"] in published])}
    cells.update({lang: _cell([(t, r) for t, r in entries if r["language"] == lang]) for lang in published})
    return {"schema": SCHEMA, "what": "measured values of pilot runs of private tasks, summed per language",
            "visibility": "private", "run": run, "cells": cells}


def _leaves(obj, where: str = "", keys: tuple = ()):
    """Every piece of text: where it stands, the keys of its place, whether it is a key, and the text."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield f"{where}.{key} (name)", keys + (str(key),), True, key
            yield from _leaves(value, f"{where}.{key}", keys + (str(key),))
    elif isinstance(obj, list):
        for n, value in enumerate(obj):
            yield from _leaves(value, f"{where}[{n}]", keys + ("[]",))
    elif isinstance(obj, str):
        yield where, keys, False, obj


def problems(data, local_names: Iterable[str] = (), shown=None) -> list[str]:
    """Every piece of text in a data file that could be a local detail: a path, an address, or a local name.
    `shown` writes the place of each in what is printed (the public form of private tasks writes it as its table
    does); by default the place is written as it stands."""
    names = [n.lower() for n in local_names if isinstance(n, str) and len(n) >= 3]
    found = []
    for where, keys, is_key, text in _leaves(data):
        place = where if shown is None else shown(keys) + (" (name)" if is_key else "")
        low = text.lower()
        if where.endswith(".judge_said"):
            if not SAID.fullmatch(text):
                found.append(f"{place}: not one plain sentence about one request")
        elif where == ".what":
            if not re.fullmatch(r"[A-Za-z ,']{1,120}", text):
                found.append(f"{place}: not plain words")
        elif PATH_LIKE.search(text) or "/" in text or not PLAIN.fullmatch(text):
            found.append(f"{place}: text that is not a plain name, version or time")
        if any(n in low for n in names):
            found.append(f"{place}: carries a local name")
    return found


def local_names() -> list[str]:
    """Names of this machine and its user that must never be written out."""
    names = [socket.gethostname().split(".")[0]]
    try:
        names.append(getpass.getuser())
    except (KeyError, OSError):
        pass
    home = Path.home()
    names.extend(part for part in home.parts[1:] if part not in ("Users", "home"))
    return names


def to_text(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the measured values of pilot runs, and nothing local.")
    parser.add_argument("batches", nargs="+", type=Path, help="batch folders of the pilot (each holds summary.json)")
    parser.add_argument("--not-counted", nargs="*", type=Path, default=[],
                        help="batch folders of starts that are not counted among the runs")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        data = collect(args.batches, args.not_counted)
    except (RecordError, OSError, ValueError) as err:
        print(f"pilot_record: {err}", file=sys.stderr)
        return 1
    found = problems(data, local_names(), _shown if data.get("visibility") == "private" else None)
    if found:
        print("pilot_record: nothing was written; the values hold local details:", file=sys.stderr)
        for line in found:
            print(f"  {line}", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(to_text(data), encoding="utf-8")
    if data.get("visibility") == "private":
        print(f"pilot_record: sums of {data['cells']['measurement']['runs']} runs of private tasks written, "
              f"{data['run']['cells_left_out']} languages left out, {data['run']['starts_not_counted']} starts not "
              f"counted")
    else:
        print(f"pilot_record: {len(data['runs'])} runs written, {len(data['starts_not_counted'])} starts not counted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

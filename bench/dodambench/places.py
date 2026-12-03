"""The two places tasks stand in: the public repository and the private one.

A private task stands only in a checkout of the private repository: a folder that holds the file
`dodam-private-tasks.toml` at its root and its tasks in `tasks/<id>/`. Its own task.toml says
`visibility = "private"`. A task is private when either mark says so, and the two marks must agree.

Every question about a place is asked of the path as it was given and of the path resolved (links followed),
and the answer is the stricter one: a link inside a public checkout that leads into a private checkout stands
in both.

What a tool makes of a private task goes to three places and no other:
- the private checkout that holds the task, and its own temporary work folders too, which stand under the
  checkout's ignored output folder (`work_folder`), so that what a run that is cut off leaves stays in the
  private place;
- a temporary folder the tool itself makes and removes;
- the pilot's five-hour guard file, which is one per user beside the token because it must count every run of
  the account: of a private task's run it holds five fields, its own random id, when the run started, when it
  ended, the agent's seconds and the longest time the run could take, and nothing of the task.
Not inside a public checkout, and not in a folder outside both, which could be a copy of the public checkout
without its git folder, or a folder a container mounts from one. A public task's work folder stands in the
system's temporary folder.

Four questions about a place are answered here and nowhere else: which public checkout holds a path, which
private checkouts hold it, whether a folder is the root of a public checkout, and whether a folder is the root of
a private checkout. Every tool asks them here.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

MARKER = "dodam-private-tasks.toml"

ON_PUBLIC = "a private task must not stand in the public repository"
MUST_SAY = 'a task of the private repository must say visibility = "private"'
IN_NEITHER = "a private task must stand in a checkout of the private repository"
OUTPUT = "the {what} of a private task is written only inside the private checkout that holds the task"
WORK = Path("out") / "work"


def _forms(path: Path | str) -> list[Path]:
    """The path as given (made absolute, links kept) and resolved."""
    given = Path(os.path.abspath(path))
    resolved = Path(path).resolve()
    return [given] if given == resolved else [given, resolved]


def _above(path: Path):
    yield path
    yield from path.parents


def _public_root(folder: Path) -> bool:
    return (folder / ".git").exists() and (folder / "bench" / "dodambench").is_dir()


def public_checkout_of(path: Path | str) -> Path | None:
    """A public checkout that holds this path as given or resolved, or None."""
    for form in _forms(path):
        for folder in _above(form):
            if _public_root(folder):
                return folder
    return None


def is_public_root(folder: Path | str) -> bool:
    """Whether this folder, as given and as resolved, is the root of a public checkout (not a folder inside one)."""
    return all(_public_root(form) for form in _forms(folder))


def is_private_root(folder: Path | str) -> bool:
    """Whether this folder, as given and as resolved, is the root of a private checkout: it holds the marker."""
    return all((form / MARKER).is_file() for form in _forms(folder))


def private_checkouts_of(path: Path | str) -> set[Path]:
    """The private checkouts that hold this path as given or resolved, each resolved."""
    found = set()
    for form in _forms(path):
        for folder in _above(form):
            if (folder / MARKER).is_file():
                found.add(folder.resolve())
                break
    return found


def is_private(said, path: Path | str) -> bool:
    """Whether a task, or what a tool made of one, is private: its field says so, or it stands in a private
    checkout."""
    return said == "private" or bool(private_checkouts_of(path))


def disagreement(said, path: Path | str) -> str | None:
    """The one message for marks that disagree, or None. `said` is the field, `path` the task's folder (or the
    folder of what a tool made of it)."""
    if is_private(said, path) and public_checkout_of(path):
        return ON_PUBLIC
    if private_checkouts_of(path) and said != "private":
        return MUST_SAY
    if said == "private" and not private_checkouts_of(path):
        return IN_NEITHER
    return None


def place_problems(task) -> list[dict]:
    """The marks of a task that disagree, as a problem of the format check."""
    said = disagreement(task.meta.get("visibility"), task.root)
    return [{"file": "task.toml", "key": "visibility", "message": said}] if said else []


def task_is_private(task) -> bool:
    return is_private(task.meta.get("visibility"), task.root)


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def output_problem(task, out: Path | str, what: str) -> str | None:
    """Why what a tool makes of a task may not go to `out`, or None when it may. A task whose marks disagree is
    refused whatever the output."""
    said = disagreement(task.meta.get("visibility"), task.root)
    if said:
        return said
    if not task_is_private(task):
        return None
    refused = OUTPUT.format(what=what)
    if public_checkout_of(out):
        return refused
    resolved = Path(out).resolve()
    holders = private_checkouts_of(task.root)
    if len(holders) == 1 and private_checkouts_of(out) == holders and _inside(resolved, next(iter(holders))):
        return None
    return refused


@contextmanager
def work_folder(task, prefix: str):
    """A temporary work folder that the tool makes and removes: for a private task under the ignored output folder
    of the private checkout that holds it, for a public task in the system's temporary folder."""
    holders = private_checkouts_of(task.root) if task_is_private(task) else set()
    if len(holders) > 1:
        raise ValueError("a private task stands in two private checkouts")
    parent = None
    if holders:
        parent = next(iter(holders)) / WORK
        parent.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)

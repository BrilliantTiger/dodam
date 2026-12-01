"""The two places tasks stand in: the public repository and the private one.

A private task stands only in a checkout of the private repository: a folder that holds the file
`dodam-private-tasks.toml` at its root and its tasks in `tasks/<id>/`. Its own task.toml says
`visibility = "private"`. The two marks must agree, and nothing of a private task, not even what a tool
makes of it, is written inside a public checkout: a git checkout that holds the package `dodambench` in its
`bench` folder. Paths are compared resolved, links followed.
"""
from __future__ import annotations

from pathlib import Path

MARKER = "dodam-private-tasks.toml"


def _here_and_above(path: Path | str):
    resolved = Path(path).resolve()
    yield resolved
    yield from resolved.parents


def public_checkout_of(path: Path | str) -> Path | None:
    """The public checkout that holds this path, or None."""
    for folder in _here_and_above(path):
        if (folder / ".git").exists() and (folder / "bench" / "dodambench").is_dir():
            return folder
    return None


def private_checkout_of(path: Path | str) -> Path | None:
    """The private checkout that holds this path, or None."""
    for folder in _here_and_above(path):
        if (folder / MARKER).is_file():
            return folder
    return None


def place_problems(task) -> list[dict]:
    """A private task inside a public checkout, or a public task in the private place."""
    said = task.meta.get("visibility")
    if said == "private" and public_checkout_of(task.root):
        return [{"file": "task.toml", "key": "visibility",
                 "message": "a private task must not stand in the public repository"}]
    if said == "public" and private_checkout_of(task.root):
        return [{"file": "task.toml", "key": "visibility",
                 "message": 'a task of the private repository must say visibility = "private"'}]
    return []


def output_problem(task, out: Path | str, what: str) -> str | None:
    """Why what a tool makes of a private task may not go to `out`, or None when it may."""
    if task.meta.get("visibility") == "private" and public_checkout_of(out):
        return f"the {what} of a private task must not be written inside the public repository"
    return None

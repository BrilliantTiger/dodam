"""Whether anything of a private task stands in the public repository. Prints counts only.

Given a checkout of the public repository and a checkout of the private one, it reads every file of every task
in the private checkout, and on the public side the tree as git would publish it (tracked files, and untracked
files that are not ignored) and, with --range, every line each commit of the range adds and every path it adds
or changes. It never prints a private file's text or name: the first line is JSON with counts, the rest is
the same in words.

What it counts, and what decides:
- canaries: public files, or the lines a commit adds to one file, that hold the canary of a private task;
- whole_files: private files whose bytes stand whole in the public tree or in a blob a commit of the range adds;
- code_files: private files other than prose and the task's own task.toml of which at least CODE_SHARE of their shingles of CODE_K tokens
  stand in one public file, every name made one placeholder (strings, numbers and keywords kept), so a copy
  with renamed names, other spacing or moved lines is found; a task.toml is the format's fixed form, and what
  is its own (the id and the canary) is counted by ids and canaries;
- prose_files: private statements (Markdown and plain text) of which at least PROSE_SHARE of their shingles of
  PROSE_K words, letters folded, stand in one public file;
- ids: public files, or the lines one commit adds to one file, in which a private task's id stands as a word;
- paths: public paths whose last part is the name of a private task's test file, or one of whose parts is a
  private task's id;
- long_lines: private lines of LINE_MIN characters or more, spaces collapsed, that stand in the public tree or
  in the added lines. This count is for a person to look at; it does not decide.
Something stands in public when any count but long_lines is above zero; then it exits 1.

It cannot find: a statement translated into another language, a task told again in other words, a solution
written again in another language, a test whose idea is taken with new code, and anything outside what it
reads (history outside the range, the tracker, messages, a model's memory).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

CODE_K = 25
PROSE_K = 8
LINE_MIN = 40
PROSE_SUFFIXES = {".md", ".txt"}
MIN_SHINGLES = 5
# The lines between a copy and a task written apart, by this tool's own measure (the highest share any file of
# one side has in a file of the other), measured on 1 December 2026. Below: the two public samples, written
# apart, share at most FLOOR_CODE of a file's runs of tokens and FLOOR_PROSE of a statement (with one task on
# each side there is no common shape to take out); the private sample against the whole public tree, with the
# common shape taken out, at most FLOOR_CODE_TREE. Above: a stand-in program with renamed names shares
# EDITED_CODE_RENAMED with its original, the same program with its two functions in the other order
# EDITED_CODE_MOVED, a stand-in statement with two words changed EDITED_PROSE. Each line stands between the two,
# with room on both sides; the tests hold both sides.
FLOOR_CODE = 0.09
FLOOR_CODE_TREE = 0.018
FLOOR_PROSE = 0.0
EDITED_CODE_RENAMED = 0.797
EDITED_CODE_MOVED = 0.626
EDITED_PROSE = 0.786
CODE_SHARE = 0.3
PROSE_SHARE = 0.3

CANARY = re.compile(r"dodam-bench-canary-[0-9a-fA-F-]{16,}")
TOKEN = re.compile(r'[A-Za-z_][A-Za-z0-9_]*|\d[\w.]*|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|\S')
WORD = re.compile(r"\w+")
KEYWORDS = frozenset("""
abstract and as assert async await bool boolean break byte case catch char class const continue def default defer
del delete do double elif else enum except export extends false final finally float fn for foreach from func go
goto if impl implements import in instanceof int interface is lambda let long loop match mod module mut namespace
new nil none not null of or package pass private protected pub public raise return self short static str string
struct super switch template this throw throws true try type typedef typeof unsafe use using var void volatile
where while with yield None True False
""".split())


class LeakCheckError(Exception):
    pass


def tokens(text: str) -> list[str]:
    return [t if t in KEYWORDS or not (t[0].isalpha() or t[0] == "_") else "I" for t in TOKEN.findall(text)]


def _shingles(items: list[str], k: int) -> set[str]:
    return {hashlib.sha1("\x1f".join(items[i:i + k]).encode()).hexdigest()[:16] for i in range(len(items) - k + 1)}


def code_shingles(text: str) -> set[str]:
    return _shingles(tokens(text), CODE_K)


def prose_shingles(text: str) -> set[str]:
    return _shingles([w.casefold() for w in WORD.findall(text)], PROSE_K)


def long_lines(text: str) -> set[str]:
    found = (" ".join(line.split()) for line in text.splitlines())
    return {line for line in found if len(line) >= LINE_MIN}


def blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def share(mine: set[str], theirs: set[str]) -> float:
    return len(mine & theirs) / len(mine) if mine else 0.0


def git(checkout: Path, *args: str) -> bytes:
    done = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True)
    if done.returncode != 0:
        raise LeakCheckError(f"git {args[0]} failed in the public checkout: "
                             f"{done.stderr.decode(errors='replace').strip()[-200:]}")
    return done.stdout


class Private:
    """What the private tasks hold, as the measures need it. Nothing of it is ever printed."""

    def __init__(self, checkout: Path):
        tasks = checkout / "tasks"
        if not tasks.is_dir():
            raise LeakCheckError("the private checkout has no tasks folder")
        self.ids = sorted(p.name for p in tasks.iterdir() if p.is_dir())
        self.files: list[tuple[str, bytes]] = []  # (how it is measured: prose, code or form, bytes)
        self.test_names: set[str] = set()
        self.canaries: set[str] = set()
        for task in self.ids:
            for path in sorted((tasks / task).rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                data = path.read_bytes()
                kind = ("form" if path == tasks / task / "task.toml"
                        else "prose" if path.suffix in PROSE_SUFFIXES else "code")
                self.files.append((kind, data))
                if path.relative_to(tasks / task).parts[0] == "tests" and path.name.startswith("test_"):
                    self.test_names.add(path.name)
                self.canaries |= set(CANARY.findall(data.decode("utf-8", errors="replace")))
            try:
                canary = tomllib.loads((tasks / task / "task.toml").read_text(encoding="utf-8")).get("canary")
            except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
                canary = None
            if isinstance(canary, str) and canary:
                self.canaries.add(canary)


def public_tree(checkout: Path) -> list[tuple[str, bytes]]:
    names = git(checkout, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split(b"\0")
    found = []
    for name in sorted({n.decode("utf-8", errors="replace") for n in names if n}):
        path = checkout / name
        if path.is_file() and not path.is_symlink():
            found.append((name, path.read_bytes()))
    return found


def range_additions(checkout: Path, span: str) -> tuple[int, list[tuple[str, bytes]], set[str]]:
    """The commits of the range: how many, the lines each adds to each file (one text per commit and file), and
    the blob ids of what they add."""
    commits = [c for c in git(checkout, "rev-list", span).decode().split() if c]
    texts, blobs = [], set()
    for commit in commits:
        raw = git(checkout, "diff-tree", "-r", "--root", "--no-commit-id", "--no-renames", "-z", "--raw",
                  "--no-abbrev", commit).split(b"\0")
        for head, name in zip(raw[0::2], raw[1::2]):
            fields = head.decode(errors="replace").split()
            if len(fields) >= 5 and fields[4] != "D":
                blobs.add(fields[3])
        # a merge's own diff is not read: what it brings in is read in the commits it brings in
        patch = git(checkout, "diff-tree", "-p", "-r", "--root", "--no-commit-id", "--unified=0", "--no-color",
                    "--no-renames", "--no-ext-diff", commit).decode("utf-8", errors="replace")
        current, added = None, {}
        for line in patch.splitlines():
            if line.startswith("+++ "):
                current = line[4:].removeprefix("b/")
                added.setdefault(current, [])
            elif line.startswith("+") and current is not None:
                added[current].append(line[1:])
        texts += [(name, "\n".join(lines).encode()) for name, lines in added.items()]
    return len(commits), texts, blobs


def task_folder(name: str) -> str | None:
    """The public task a path of the public tree belongs to, or None."""
    parts = Path(name).parts
    return parts[2] if len(parts) > 3 and parts[:2] == ("bench", "tasks") else None


def common(sets: list[set[str]], folders: list[str | None]) -> set[str]:
    seen: dict[str, set[str]] = {}
    for shingles, folder in zip(sets, folders):
        if folder is not None:
            for shingle in shingles:
                seen.setdefault(shingle, set()).add(folder)
    return {shingle for shingle, where in seen.items() if len(where) > 1}


def check(public: Path, private: Path, span: str | None = None) -> dict:
    hidden = Private(private)
    tree = public_tree(public)
    commits, added, blobs = range_additions(public, span) if span else (0, [], set())
    texts = [data.decode("utf-8", errors="replace") for _, data in tree + added]
    paths = [name for name, _ in tree + added]
    tree_hashes = {hashlib.sha256(data).hexdigest() for _, data in tree}
    code_sets = [code_shingles(text) for text in texts]
    prose_sets = [prose_shingles(text) for text in texts]
    # the form's common shape: what stands in the files of two or more public tasks is no task's own
    folders = [task_folder(name) for name in paths]
    common_code, common_prose = common(code_sets, folders), common(prose_sets, folders)
    public_lines = set().union(*(long_lines(text) for text in texts)) if texts else set()

    canaries = sum(any(c in text for c in hidden.canaries) for text in texts)
    whole = sum(hashlib.sha256(data).hexdigest() in tree_hashes or blob_id(data) in blobs
                for _, data in hidden.files)
    code_files = prose_files = 0
    highest = {"code": 0.0, "prose": 0.0}
    lines = set()
    for measure, data in hidden.files:
        text = data.decode("utf-8", errors="replace")
        lines |= long_lines(text) & public_lines
        if measure == "form":
            continue
        prose = measure == "prose"
        kind, mine, sets, line = (("prose", prose_shingles(text) - common_prose, prose_sets, PROSE_SHARE) if prose
                                  else ("code", code_shingles(text) - common_code, code_sets, CODE_SHARE))
        if len(mine) < MIN_SHINGLES:
            continue
        best = max((share(mine, theirs) for theirs in sets), default=0.0)
        highest[kind] = max(highest[kind], best)
        if best >= line:
            if prose:
                prose_files += 1
            else:
                code_files += 1
    ids = set(hidden.ids)
    id_words = [re.compile(r"(?<![a-z0-9-])" + re.escape(task) + r"(?![a-z0-9-])") for task in hidden.ids]
    id_hits = sum(any(word.search(text) for word in id_words) for text in texts)
    path_hits = sum(Path(name).name in hidden.test_names or bool(ids & set(Path(name).parts)) for name in paths)
    counts = {"private_tasks": len(hidden.ids), "private_files": len(hidden.files), "public_files": len(tree),
              "commits_read": commits, "canaries": canaries, "whole_files": whole, "code_files": code_files,
              "prose_files": prose_files, "ids": id_hits, "paths": path_hits, "long_lines": len(lines),
              "highest_code_share": round(highest["code"], 3), "highest_prose_share": round(highest["prose"], 3)}
    counts["stands_in_public"] = any(counts[k] for k in ("canaries", "whole_files", "code_files", "prose_files",
                                                         "ids", "paths"))
    return counts


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--public", type=Path, required=True, help="the root of a checkout of the public repository")
    p.add_argument("--private", type=Path, required=True, help="the root of a checkout of the private repository")
    p.add_argument("--range", help="also every commit of this range of the public checkout, as git names it")
    a = p.parse_args(argv)
    try:
        counts = check(a.public, a.private, a.range)
    except (LeakCheckError, OSError) as exc:
        # an error of the system names a file; the name may be a private one, so only its kind is said
        message = str(exc) if isinstance(exc, LeakCheckError) else f"a file could not be read ({type(exc).__name__})"
        said = {"severity": "error", "file": "private_leak", "key": "", "message": message}
        print(json.dumps({"problems": [said]}))
        print(f"private_leak: {said['message']}", file=sys.stderr)
        return 2
    print(json.dumps(counts))
    print(f"stands in public: {'yes' if counts['stands_in_public'] else 'no'} "
          f"(canaries {counts['canaries']}, whole files {counts['whole_files']}, code {counts['code_files']}, "
          f"prose {counts['prose_files']}, ids {counts['ids']}, paths {counts['paths']}; {counts['private_tasks']} private tasks, "
          f"{counts['public_files']} public files, {counts['commits_read']} commits)")
    print(f"long lines in common: {counts['long_lines']}; long lines are counted for a person to look at; "
          f"they do not decide")
    return 1 if counts["stands_in_public"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

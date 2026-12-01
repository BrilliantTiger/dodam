"""Whether anything of a private task stands in the public repository. Prints counts only.

Given a checkout of the public repository and a checkout of the private one, it reads every file of every task
in the private checkout, and on the public side these parts, each whole, printing for each how many things it
listed and how many it read:
- the folder: every file under the public checkout's root but git's own folder, tracked, untracked and ignored
  alike, since a session that works in the checkout reads the folder and not only what git would publish;
- the index: what the next commit would hold, where it differs from the folder;
- git's store: every object the public checkout's store holds, reachable or not (every branch of every worktree,
  a stash, a commit that was dropped);
- with --range, what a push of the range would send: the objects its commits reach and the commit it starts from
  does not, every path of every tree of its commits, and its commits' messages. Merges are read like any commit.
No patch text is parsed anywhere. It never prints a private file's text or name, nor a figure measured on one: the
first line is JSON with counts, the rest is the same in words.

It gives one of three answers. Something stands in public (exit 1): a count below that decides is above zero.
Nothing stands in public (exit 0): only when everything it listed was read. It could not say (exit 2): something
it listed was not read (a file or a folder it could not open, a name that is not UTF-8, a link inside a private
task, which it does not follow), or there is nothing to answer over (no private task, no tasks folder, a private
side that is not the root of a private checkout, a public side that is not the root of a public checkout or that
holds a marker, one folder for both, no public file), or the range could not be read; it prints a count for each
kind of reason and no name. Whether a folder is the root of a checkout it asks the places module, before anything
is read: given a folder inside a checkout it never answers over that part.

What it counts. Canaries, ids, whole files, paths and test files' names are searched in every part; the two
measures of likeness (code and prose) are taken on the folder's tracked and untracked files, the index and a
range's files, not on ignored files nor on the rest of the store. A file that is not UTF-8 text is searched as
bytes and, where it decodes as UTF-16, as that text; such files are counted and decide nothing by themselves.
- canaries: public files, link targets, objects or commit messages that hold the canary of a private task;
- whole_files: private files whose bytes stand whole in a public file or object;
- code_files: private files other than prose and the task's own task.toml of which at least CODE_SHARE of their
  shingles of CODE_K tokens stand in one public file, every name made one placeholder (strings, numbers and
  keywords kept), so a copy with renamed names, other spacing or moved lines is found;
- prose_files: private statements (Markdown and plain text) of which at least PROSE_SHARE of their shingles of
  PROSE_K words, letters folded, stand in one public file;
- ids: public files, link targets, objects or messages in which a private task's id stands as a word (ID_WORD:
  not inside a longer run of letters, digits and hyphens);
- paths: public paths, and names in git's trees, in which a private task's id stands as a word anywhere;
- test_file_names: public paths, and names in git's trees, whose last part is the name of a file under a private
  task's tests folder that begins with test_; counted apart from paths, so that a "yes" says which of the two it was;
- links_into_private: public links whose target lies inside the private checkout;
- long_lines (decides nothing): private lines of LINE_MIN characters or more, spaces collapsed, found in public;
- form_files (decides nothing): private files that are the form's own: empty, or, with a range, whole in two or
  more public tasks of the tree the range starts from;
- private_files_at_half_the_line (decides nothing): private files whose likeness reaches half of its line.
The form's common shape, what stands in the files of two or more public tasks, is taken out of a private file
before it is measured: from the tree of the commit the range starts from. Without a range nothing is taken out,
and the tool says so.

--try-id <id> asks, before an id is taken for a new private task, whether it already stands as a word in the
public folder, index or store; --try-name <name> asks the same of a test file's name, before the file is
committed to a private task: whether a file of that name stands in the public folder (ignored files too), the
index or any tree of the store. Each answers as the check does: exit 1 when it stands, 0 when it does not, 2 when
something could not be read or the public side is not the root of a public checkout.

It cannot find: a statement translated into another language, a task told again in other words, a solution
written again in another language, a test whose idea is taken with new code, text copied into two or more public
tasks before the range, content compressed or encoded inside a file, the name of a branch or a tag, the private
repository's own history and its other branches (it reads the private checkout as it stands), and anything
outside what it reads (the tracker, messages between sessions, a model's memory).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path

from . import places

CODE_K = 25
PROSE_K = 8
LINE_MIN = 40
PROSE_SUFFIXES = {".md", ".txt"}
MIN_SHINGLES = 5
# The lines between a copy and a task written apart, by this tool's own measure (the highest share any file of
# one side has in a file of the other), measured on 1 December 2026 on public material and stand-ins only.
# Below: the two public samples, written apart, share at most FLOOR_CODE of a file's runs of tokens and
# FLOOR_PROSE of a statement (with one task on each side there is no common shape to take out). Above: a
# stand-in program with renamed names shares EDITED_CODE_RENAMED with its original, the same program with its two
# functions in the other order EDITED_CODE_MOVED, a stand-in statement with two words changed EDITED_PROSE. Each
# line stands between the two, with room on both sides; the tests hold both sides.
FLOOR_CODE = 0.09
FLOOR_PROSE = 0.0
EDITED_CODE_RENAMED = 0.797
EDITED_CODE_MOVED = 0.626
EDITED_PROSE = 0.786
CODE_SHARE = 0.3
PROSE_SHARE = 0.3

CANARY = re.compile(r"dodam-bench-canary-[0-9a-fA-F-]{16,}")
TOKEN = re.compile(r'[A-Za-z_][A-Za-z0-9_]*|\d[\w.]*|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|\S')
WORD = re.compile(r"\w+")
ID_WORD = r"(?<![A-Za-z0-9-]){}(?![A-Za-z0-9-])"
KEYWORDS = frozenset("""
abstract and as assert async await bool boolean break byte case catch char class const continue def default defer
del delete do double elif else enum except export extends false final finally float fn for foreach from func go
goto if impl implements import in instanceof int interface is lambda let long loop match mod module mut namespace
new nil none not null of or package pass private protected pub public raise return self short static str string
struct super switch template this throw throws true try type typedef typeof unsafe use using var void volatile
where while with yield None True False
""".split())
DECIDING = ("canaries", "whole_files", "code_files", "prose_files", "ids", "paths", "test_file_names",
            "links_into_private")
NOT_PUBLIC_ROOT = "public_is_not_the_root_of_a_public_checkout"
NOT_PRIVATE_ROOT = "private_is_not_the_root_of_a_private_checkout"
PARTS = ("private", "folder", "index", "store", "range")
LINK_MODE, GITLINK_MODE = "120000", "160000"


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


def git(checkout: Path, *args: str, what: str = "", given: bytes | None = None) -> bytes:
    done = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, input=given)
    if done.returncode != 0:
        said = done.stderr.decode(errors="replace").strip()[-200:]
        raise LeakCheckError(f"{what}: {said}" if what else f"git {args[0]} failed in the public checkout: {said}")
    return done.stdout


def _objects_in(stream, read) -> list | None:
    head = stream()
    if not head:
        return None
    fields = head.split()
    if len(fields) != 3:
        raise LeakCheckError("git cat-file could not give an object of the public checkout")
    data = read(int(fields[2]))
    read(1)
    return [fields[0].decode(), fields[1].decode(), data]


def objects(checkout: Path, ids: list[str] | None):
    """git's objects as (id, type, content): those named, or with None every object of the store, which is read
    as a stream so that the whole store is never held at once."""
    if ids is not None:
        out = git(checkout, "cat-file", "--batch", given="".join(f"{i}\n" for i in ids).encode())
        at = [0]

        def line() -> bytes:
            if at[0] >= len(out):
                return b""
            end = out.index(b"\n", at[0])
            found, at[0] = out[at[0]:end + 1], end + 1
            return found

        def read(size: int) -> bytes:
            found, at[0] = out[at[0]:at[0] + size], at[0] + size
            return found
        while (one := _objects_in(line, read)) is not None:
            yield tuple(one)
        return
    proc = subprocess.Popen(["git", "-C", str(checkout), "cat-file", "--batch-all-objects", "--batch", "--unordered"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        while (one := _objects_in(proc.stdout.readline, proc.stdout.read)) is not None:
            yield tuple(one)
    finally:
        proc.stdout.close()
        if proc.wait() != 0:
            raise LeakCheckError("git cat-file failed in the public checkout")


def tree_entries(data: bytes):
    """The (mode, name, id) of each entry of a tree object."""
    at = 0
    while at < len(data):
        space = data.index(b" ", at)
        nul = data.index(b"\0", space)
        yield data[at:space].decode(), data[space + 1:nul], data[nul + 1:nul + 21].hex()
        at = nul + 21


class Searcher:
    """What the private tasks are searched by: their canaries and ids, as bytes, and their test files' names."""

    def __init__(self, canaries: set[str], ids: list[str], test_names: set[str]):
        self.canaries = [c.encode() for c in sorted(canaries)]
        self.ids = [re.compile(ID_WORD.format(re.escape(i)).encode()) for i in ids]
        self.id_texts = [re.compile(ID_WORD.format(re.escape(i))) for i in ids]
        self.test_names = test_names

    @staticmethod
    def views(data: bytes) -> tuple[list[bytes], bool]:
        """The bytes, and for a file that is not UTF-8 text its UTF-16 reading too; and whether it is text."""
        text = b"\0" not in data
        if text:
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                text = False
        if text:
            return [data], True
        found = [data]
        try:
            found.append(data.decode("utf-16").encode("utf-8"))
        except UnicodeDecodeError:
            pass
        return found, False

    def canary_in(self, views: list[bytes]) -> bool:
        return any(c in v for v in views for c in self.canaries)

    def id_in(self, views: list[bytes]) -> bool:
        return any(r.search(v) for v in views for r in self.ids)

    def id_in_path(self, path: str) -> bool:
        return any(r.search(path) for r in self.id_texts)

    def test_name(self, path: str) -> bool:
        return Path(path).name in self.test_names


class Part:
    def __init__(self, name: str):
        self.name = name
        self.listed = self.read = self.not_text = 0
        self.canaries = self.ids = 0
        self.paths: set[str] = set()
        self.names: set[str] = set()
        self.not_read: Counter = Counter()

    def counts(self) -> dict:
        return {"listed": self.listed, "read": self.read, "canaries": self.canaries, "ids": self.ids,
                "paths": len(self.paths), "test_file_names": len(self.names), "not_text": self.not_text}


class Private:
    """What the private tasks hold, as the measures need it. Nothing of it is ever printed."""

    def __init__(self, checkout: Path):
        tasks = checkout / "tasks"
        self.part = Part("private")
        self.ids: list[str] = []
        self.files: list[tuple[str, bytes]] = []  # (how it is measured: prose, code or form, bytes)
        self.test_names: set[str] = set()
        self.canaries: set[str] = set()
        for entry in self._entries(tasks):
            if entry.is_symlink():
                self.part.listed += 1
                self.part.not_read["links_not_followed"] += 1
            elif entry.is_dir(follow_symlinks=False):
                self.ids.append(entry.name)
        self.ids.sort()
        for task in self.ids:
            self._walk(tasks / task, tasks / task)
            try:
                canary = tomllib.loads((tasks / task / "task.toml").read_text(encoding="utf-8")).get("canary")
            except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
                canary = None
            if isinstance(canary, str) and canary:
                self.canaries.add(canary)

    def _entries(self, folder: Path) -> list[os.DirEntry]:
        try:
            with os.scandir(folder) as found:
                return sorted(found, key=lambda e: e.name)
        except OSError:
            self.part.not_read["folders_not_read"] += 1
            return []

    def _walk(self, folder: Path, task: Path) -> None:
        for entry in self._entries(folder):
            path = Path(entry.path)
            if entry.is_symlink():
                self.part.listed += 1
                self.part.not_read["links_not_followed"] += 1
                continue
            if entry.is_dir(follow_symlinks=False):
                self._walk(path, task)
                continue
            self.part.listed += 1
            try:
                entry.name.encode("utf-8")
            except UnicodeEncodeError:
                self.part.not_read["names_not_decoded"] += 1
                continue
            try:
                if not entry.is_file(follow_symlinks=False):
                    # a named pipe, a socket or a device: opening it may wait for ever, so it is not opened
                    raise OSError("not a file")
                data = path.read_bytes()
            except OSError:
                self.part.not_read["files_not_read"] += 1
                continue
            self.part.read += 1
            kind = "form" if path == task / "task.toml" else "prose" if path.suffix in PROSE_SUFFIXES else "code"
            self.files.append((kind, data))
            if path.relative_to(task).parts[0] == "tests" and path.name.startswith("test_"):
                self.test_names.add(path.name)
            self.canaries |= set(CANARY.findall(data.decode("utf-8", errors="replace")))


class Public:
    """Reads the parts of the public side. What may be measured for likeness is kept as text; of the rest only
    what the searches found, the hashes of whole files, and the links into the private checkout."""

    def __init__(self, root: Path, private_root: Path | None, searcher: Searcher):
        self.root, self.searcher = root, searcher
        self.private_root = private_root.resolve() if private_root is not None else None
        self.parts = {name: Part(name) for name in PARTS[1:]}
        self.texts: list[tuple[str, str]] = []  # (path, text) measured for likeness
        self.hashes: set[str] = set()  # sha256 of every public file and object
        self.blob_ids: set[str] = set()
        self.links_into_private: set[str] = set()
        self.commits_read = 0

    def _piece(self, part: Part, data: bytes, path: str | None, measured: bool = False, link: bool = False):
        views, text = self.searcher.views(data)
        part.not_text += not text
        part.canaries += self.searcher.canary_in(views)
        part.ids += self.searcher.id_in(views)
        self.hashes.add(hashlib.sha256(data).hexdigest())
        if path is not None:
            self._path(part, path)
        if link and path is not None and self.points_into_private(path, data):
            self.links_into_private.add(path)
        if measured and text:
            self.texts.append((path or "", data.decode("utf-8")))

    def _path(self, part: Part, path: str) -> None:
        """A path, or a name in a tree: an id in it, and a test file's name as its last part, counted apart."""
        if self.searcher.id_in_path(path):
            part.paths.add(path)
        if self.searcher.test_name(path):
            part.names.add(path)

    def points_into_private(self, name: str, target: bytes) -> bool:
        if self.private_root is None:
            return False
        where = (self.root / name).parent / os.fsdecode(target)
        resolved = Path(os.path.normpath(os.path.abspath(where))).resolve()
        return resolved == self.private_root or self.private_root in resolved.parents

    def read_folder(self) -> dict[str, str]:
        """Every file under the root but git's own folder. Gives the blob id of each file read, by path."""
        part = self.parts["folder"]
        # which files git ignores decides only what is measured for likeness; a folder git cannot open is
        # counted by the walk below, so git's own complaint about it does not stop the reading
        listed = subprocess.run(["git", "-C", str(self.root), "ls-files", "-z", "--others", "--ignored",
                                 "--exclude-standard", "--directory"], capture_output=True).stdout
        ignored = {n.decode("utf-8", "surrogateescape").rstrip("/") for n in listed.split(b"\0") if n}
        found: dict[str, str] = {}

        def is_ignored(rel: str) -> bool:
            parts = rel.split("/")
            return any("/".join(parts[:n]) in ignored for n in range(1, len(parts) + 1))

        def walk(folder: Path, rel: str) -> None:
            try:
                with os.scandir(folder) as listing:
                    entries = sorted(listing, key=lambda e: e.name)
            except OSError:
                part.not_read["folders_not_read"] += 1
                return
            for entry in entries:
                if not rel and entry.name == ".git":
                    continue
                name = f"{rel}/{entry.name}" if rel else entry.name
                if entry.is_dir(follow_symlinks=False):
                    walk(Path(entry.path), name)
                    continue
                part.listed += 1
                try:
                    name.encode("utf-8")
                except UnicodeEncodeError:
                    part.not_read["names_not_decoded"] += 1
                    continue
                try:
                    if entry.is_symlink():
                        data = os.fsencode(os.readlink(entry.path))
                        self._piece(part, data, name, link=True)
                    elif not entry.is_file(follow_symlinks=False):
                        # a named pipe, a socket or a device: opening it may wait for ever, so it is not opened
                        part.not_read["files_not_read"] += 1
                        continue
                    else:
                        data = Path(entry.path).read_bytes()
                        self._piece(part, data, name, measured=not is_ignored(name))
                except OSError:
                    part.not_read["files_not_read"] += 1
                    continue
                found[name] = blob_id(data)
                self.blob_ids.add(found[name])
                part.read += 1
        walk(self.root, "")
        return found

    def read_index(self, folder: dict[str, str]) -> None:
        """What the next commit would hold, where it differs from the folder."""
        part = self.parts["index"]
        staged = []
        for line in git(self.root, "ls-files", "-z", "--stage").split(b"\0"):
            if line:
                head, raw = line.split(b"\t", 1)
                mode, sha = head.split()[:2]
                part.listed += 1
                try:
                    name = raw.decode("utf-8")
                except UnicodeDecodeError:
                    part.not_read["names_not_decoded"] += 1
                    continue
                if mode.decode() == GITLINK_MODE:
                    part.not_read["links_not_followed"] += 1
                    continue
                self._path(part, name)
                if folder.get(name) == sha.decode():
                    part.read += 1
                else:
                    staged.append((name, mode.decode(), sha.decode()))
        by_id = {sha: (name, mode) for name, mode, sha in staged}
        for sha, kind, data in objects(self.root, sorted(by_id)):
            name, mode = by_id[sha]
            self._piece(part, data, name, measured=True, link=mode == LINK_MODE)
            self.blob_ids.add(sha)
            part.read += sum(1 for n, m, s in staged if s == sha)

    def read_store(self) -> None:
        """Every object of git's store, reachable or not."""
        part = self.parts["store"]
        for sha, kind, data in objects(self.root, None):
            part.listed += 1
            if kind == "tree":
                for mode, raw, _ in tree_entries(data):
                    self._path(part, raw.decode("utf-8", "surrogateescape"))
            else:
                self._piece(part, data, None)
                if kind == "blob":
                    self.blob_ids.add(sha)
            part.read += 1

    def read_range(self, span: str) -> None:
        """What a push of the range would send: its objects, every path of its commits' trees, its messages."""
        part = self.parts["range"]
        listing = git(self.root, "rev-list", "--objects", span, what="the range could not be read").decode()
        lines = listing.split("\n")  # git ends each line of the listing with a line feed
        ids = [line.split(" ", 1)[0] for line in lines if line]
        named = {line.split(" ", 1)[0]: line.split(" ", 1)[1] for line in lines if " " in line}
        modes = {}
        for sha, kind, data in objects(self.root, ids):
            part.listed += 1
            if kind == "commit":
                self.commits_read += 1
                self._piece(part, data, None)
                for line in git(self.root, "ls-tree", "-r", "-z", sha).split(b"\0"):
                    if line:
                        head, raw = line.split(b"\t", 1)
                        modes[head.split()[2].decode()] = head.split()[0].decode()
                        self._path(part, raw.decode("utf-8", "surrogateescape"))
            elif kind == "blob":
                path = named.get(sha)
                self._piece(part, data, path, measured=True, link=modes.get(sha) == LINK_MODE)
                self.blob_ids.add(sha)
            part.read += 1


def start_tree(root: Path, span: str) -> list[tuple[str, bytes]]:
    """The files of the tree of the commit the range starts from: the first commit it leaves out."""
    starts = [line[1:] for line in git(root, "rev-parse", span, what="the range could not be read").decode().split()
              if line.startswith("^")]
    if not starts:
        return []
    found = {}
    for line in git(root, "ls-tree", "-r", "-z", starts[0]).split(b"\0"):
        if line:
            head, raw = line.split(b"\t", 1)
            mode, kind, sha = head.split()
            if kind == b"blob":
                found.setdefault(sha.decode(), []).append(raw.decode("utf-8", "surrogateescape"))
    files = []
    for sha, _, data in objects(root, sorted(found)):
        files += [(name, data) for name in found[sha]]
    return files


def task_folder(name: str) -> str | None:
    parts = name.split("/")
    return parts[2] if len(parts) > 3 and parts[:2] == ["bench", "tasks"] else None


def form_of_the_start(files: list[tuple[str, bytes]]) -> tuple[set[str], set[str], set[str]]:
    """The form's common shape in the start tree: code and prose shingles, and the hashes of whole files, that
    stand in two or more public tasks."""
    code: dict[str, set[str]] = {}
    prose: dict[str, set[str]] = {}
    whole: dict[str, set[str]] = {}
    for name, data in files:
        folder = task_folder(name)
        if folder is None:
            continue
        whole.setdefault(hashlib.sha256(data).hexdigest(), set()).add(folder)
        text = data.decode("utf-8", errors="replace")
        for shingle in code_shingles(text):
            code.setdefault(shingle, set()).add(folder)
        for shingle in prose_shingles(text):
            prose.setdefault(shingle, set()).add(folder)
    twice = lambda seen: {key for key, where in seen.items() if len(where) > 1}  # noqa: E731
    return twice(code), twice(prose), twice(whole)


def _nothing(reason: str) -> dict:
    return {"could_not_say": {reason: 1}, "stands_in_public": None}


def check(public_root: Path, private_root: Path, span: str | None = None) -> dict:
    if public_root.resolve() == private_root.resolve():
        return _nothing("one_folder_for_both")
    if not places.is_private_root(private_root):
        return _nothing(NOT_PRIVATE_ROOT)
    if not (private_root / "tasks").is_dir():
        return _nothing("no_private_tasks_folder")
    if not places.is_public_root(public_root):
        return _nothing(NOT_PUBLIC_ROOT)
    if places.private_checkouts_of(public_root):
        return _nothing("public_has_a_marker")
    hidden = Private(private_root)
    if not hidden.ids and not hidden.part.not_read:
        return _nothing("no_private_task")
    public = Public(public_root, private_root, Searcher(hidden.canaries, hidden.ids, hidden.test_names))
    folder = public.read_folder()
    if not public.parts["folder"].listed:
        return _nothing("no_public_file")
    public.read_index(folder)
    public.read_store()
    if span:
        public.read_range(span)
        common_code, common_prose, common_whole = form_of_the_start(start_tree(public_root, span))
    else:
        common_code, common_prose, common_whole = set(), set(), set()

    texts = [text for _, text in public.texts]
    code_sets = [code_shingles(text) for text in texts]
    prose_sets = [prose_shingles(text) for text in texts]
    public_lines = set().union(*(long_lines(text) for text in texts)) if texts else set()
    whole = form = code_files = prose_files = 0
    half = {"code": 0, "prose": 0}
    lines = set()
    for measure, data in hidden.files:
        digest = hashlib.sha256(data).hexdigest()
        if not data or digest in common_whole:
            form += 1
            continue
        whole += digest in public.hashes or blob_id(data) in public.blob_ids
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
        half[kind] += best >= line / 2
        if best >= line:
            if prose:
                prose_files += 1
            else:
                code_files += 1
    parts = {"private": hidden.part, **public.parts}
    not_read: Counter = Counter()
    for part in parts.values():
        not_read += part.not_read
    paths = set().union(*(part.paths for part in public.parts.values()))
    names = set().union(*(part.names for part in public.parts.values()))
    counts = {"private_tasks": len(hidden.ids), "commits_read": public.commits_read,
              "canaries": sum(p.canaries for p in public.parts.values()), "whole_files": whole,
              "code_files": code_files, "prose_files": prose_files,
              "ids": sum(p.ids for p in public.parts.values()), "paths": len(paths),
              "test_file_names": len(names),
              "links_into_private": len(public.links_into_private), "long_lines": len(lines), "form_files": form,
              "private_files_at_half_the_line": half,
              "common_shape": "from the range's start" if span else "not taken out",
              "parts": {name: part.counts() for name, part in parts.items() if name != "range" or span},
              "could_not_say": {reason: n for reason, n in sorted(not_read.items()) if n}}
    found = any(counts[k] for k in DECIDING)
    counts["stands_in_public"] = True if found else None if counts["could_not_say"] else False
    return counts


def _try(public_root: Path, searcher: Searcher, key: str, found) -> dict:
    """Whether something stands in the public folder, index or store, read by the same code as the check."""
    if not places.is_public_root(public_root):
        return {key: None, "could_not_say": {NOT_PUBLIC_ROOT: 1}}
    public = Public(public_root, None, searcher)
    folder = public.read_folder()
    public.read_index(folder)
    public.read_store()
    stands = any(found(p) for p in public.parts.values())
    not_read: Counter = Counter()
    for part in public.parts.values():
        not_read += part.not_read
    said = {key: True if stands else None if not_read else False}
    if not_read and not stands:
        said["could_not_say"] = dict(sorted(not_read.items()))
    return said


def try_id(public_root: Path, candidate: str) -> dict:
    """Whether an id stands as a word in the public folder, index or store."""
    return _try(public_root, Searcher(set(), [candidate], set()), "id_stands_in_public",
                lambda part: part.ids or part.paths)


def try_name(public_root: Path, name: str) -> dict:
    """Whether a file of this name stands in the public folder, ignored files too, the index or a tree of the
    store."""
    return _try(public_root, Searcher(set(), [], {name}), "name_stands_in_public", lambda part: part.names)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--public", type=Path, required=True, help="the root of a checkout of the public repository")
    p.add_argument("--private", type=Path, help="the root of a checkout of the private repository")
    p.add_argument("--range", help="also every commit of this range of the public checkout, as git names it")
    p.add_argument("--try-id", help="whether this id, before it is taken, stands in the public folder or store")
    p.add_argument("--try-name", help="whether a file of this name, before a private test file takes it, stands in "
                                      "the public folder, index or store")
    a = p.parse_args(argv)
    if sum(x is not None for x in (a.private, a.try_id, a.try_name)) != 1:
        p.error("give --private, or --try-id, or --try-name")
    if a.try_name is not None and (not a.try_name or "/" in a.try_name or a.try_name in (".", "..")):
        p.error("--try-name takes a file's name, without a folder")
    if a.try_id is not None and not a.try_id:
        p.error("--try-id takes a task's id")
    try:
        if a.try_id is not None or a.try_name is not None:
            said, key = ((try_id(a.public, a.try_id), "id_stands_in_public") if a.try_id is not None
                         else (try_name(a.public, a.try_name), "name_stands_in_public"))
            print(json.dumps(said))
            return {True: 1, False: 0, None: 2}[said[key]]
        counts = check(a.public, a.private, a.range)
    except (LeakCheckError, OSError, ValueError, KeyError, IndexError) as exc:
        # an error of the system names a file; the name may be a private one, so only its kind is said
        message = str(exc) if isinstance(exc, LeakCheckError) else f"it could not read on ({type(exc).__name__})"
        said = {"severity": "error", "file": "private_leak", "key": "", "message": message}
        print(json.dumps({"problems": [said], "stands_in_public": None}))
        print(f"private_leak: could not say: {said['message']}", file=sys.stderr)
        return 2
    print(json.dumps(counts))
    answer = {True: "yes", False: "no", None: "could not say"}[counts["stands_in_public"]]
    if "parts" not in counts:
        print(f"stands in public: {answer}; there is nothing to answer over: "
              + ", ".join(reason.replace("_", " ") for reason in counts["could_not_say"]))
        return 2
    print(f"stands in public: {answer} (canaries {counts['canaries']}, whole files {counts['whole_files']}, "
          f"code {counts['code_files']}, prose {counts['prose_files']}, ids {counts['ids']}, "
          f"paths with an id {counts['paths']}, names of private test files {counts['test_file_names']}, "
          f"links into the private checkout {counts['links_into_private']}; "
          f"{counts['private_tasks']} private tasks, {counts['commits_read']} commits of the range)")
    print("read: " + "; ".join(f"{name} {part['read']} of {part['listed']}" for name, part in counts["parts"].items()))
    if counts["could_not_say"]:
        print("not read: " + ", ".join(f"{reason.replace('_', ' ')} {n}"
                                       for reason, n in counts["could_not_say"].items()))
    if counts["common_shape"] == "not taken out":
        print("the form's common shape is not taken out: no range was given")
    print(f"files of the form, counted apart: {counts['form_files']}; long lines in common: {counts['long_lines']}; "
          f"long lines are counted for a person to look at; they do not decide")
    return {True: 1, False: 0, None: 2}[counts["stands_in_public"]]


if __name__ == "__main__":
    raise SystemExit(main())

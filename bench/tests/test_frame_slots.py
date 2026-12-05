"""The frame's table, made so that what it judges is what the tool reads.

One reader is made from the table's rows. Each command is a row: its options, each with the kind of its value, the
options it needs and those it takes once, and its slots, each of a kind. No command is read by a branch of its own.
A path of this computer, wherever it stands (a side of a copy, the source of a volume), is judged and then written as
one value of its own type, and that type is made in one place only; the writer writes no other. A value with more
than one spelling is written in one. Each cap is the largest that the repository gives and no larger, and the task
check refuses a task that asks for more. A caller gives the start of the tool only the keywords that the
repository's callers use; the folder the tool starts in and its environment are the frame's. The tool reads its
settings from a folder of the frame's own and talks to the daemon at a fixed address, never to what the account's
home folder or the caller's environment names.

The cases are made here from the frame's rows and from samples of each kind written in this file, not taken from the
frame. The tools are stand-ins."""
from __future__ import annotations

import ast
import collections
import itertools
import json
import os
import pwd
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from conftest import note_figures
from dodambench import frame
from dodambench.task import PROCESS_CAP, load_task, task_problems
from test_frame_table import tools  # noqa: F401 - the fixture of the frame's stand-ins

REPO = Path(__file__).resolve().parents[2]
BENCH = REPO / "bench"
IMAGE = "dodam-bench/python:dev"
OWN = "dodam.frame.run"
ACCOUNT_HOME = pwd.getpwuid(os.getuid()).pw_dir
# the commands the table has, each a row
HEADS = ("run", "create", "start", "rm", "inspect", "cp", "info", "image inspect", "volume create", "volume rm")
# rows whose command, given again, meets what the first one changed (a removed name, a volume made already)
NOT_AGAIN = ("rm", "volume rm", "volume create")


def _program(path: Path, body: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o700)
    return str(path)


def tracked_python() -> list[str]:
    listed = subprocess.run(["git", "ls-files", "*.py"], cwd=REPO, capture_output=True, text=True, check=True)
    return listed.stdout.split()


def without_own_words(call: list[str]) -> list[str]:
    """The words the tool got, without those the frame adds of its own: its mark, its id file, the words that keep
    the tool from fetching an image, and the type it names when it asks about a container."""
    kept, i = [], 0
    while i < len(call):
        word, after = call[i], call[i + 1] if i + 1 < len(call) else None
        if (word == "--label" and (after or "").startswith(OWN + "=")) or word == "--cidfile" or \
                (word, after) in (("--pull", "never"), ("--type", "container")):
            i += 2
            continue
        kept.append(word)
        i += 1
    return kept


class Place:
    """What the cases of one test name: a container and a volume of the batch, a folder in the batch's own
    temporary folder and a link to it, and new names."""

    def __init__(self, tools):
        self.tools = tools
        frame.run(["docker", "create", "--name", "mine", IMAGE], capture_output=True, check=True)
        frame.run(["docker", "volume", "create", "asked"], capture_output=True, check=True)
        held = frame.current()
        self.folder = Path(held.tmp) / "given"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.real = os.path.realpath(self.folder)
        self.link = Path(held.tmp) / "link"
        if not self.link.is_symlink():
            self.link.symlink_to(self.folder)
        self.count = itertools.count()

    def fresh(self, what: str = "box") -> str:
        return f"{what}-{next(self.count)}"

    def container(self) -> str:
        """A new container of the batch, for a case that removes it."""
        name = self.fresh("gone")
        frame.run(["docker", "create", "--name", name, IMAGE], capture_output=True, check=True)
        return name

    def volume(self) -> str:
        name = self.fresh("vol")
        frame.run(["docker", "volume", "create", name], capture_output=True, check=True)
        return name


def option_samples(kind: str, p: Place) -> tuple[list[tuple[str, str]], list[str]]:
    """For each kind of an option's value: the values the frame passes, each with the one way it is written, and
    values it refuses. Written here by hand; the bounds are the frame's constants, which the test of the caps holds
    to the largest the repository gives."""
    most_mb, most_cases = frame.MOST_MEMORY_MB, frame.MOST_CASES_MB
    most_cpus, most_processes = frame.MOST_CPUS, frame.MOST_PROCESSES
    cases = "/dodam-cases:rw,exec,nosuid,nodev,size={}m{},mode=0711"
    gib = [(f"{most_mb // 1024}g", f"{most_mb}m")] if most_mb % 1024 == 0 else []
    samples = {
        "new container": ([(name, name) for name in (p.fresh(), "a" + "b" * 127)],
                          ["-x", "a/b", ".a", "a" + "b" * 128, ""]),
        "no network": ([("none", "none")], ["host", "bridge", "container:mine"]),
        "root": ([("0", "0")], ["1000", "root", "0:0"]),
        "memory": ([("1m", "1m"), ("1g", "1024m"), ("1024m", "1024m"), (f"{most_mb}m", f"{most_mb}m")] + gib,
                   ["0m", "0g", f"{most_mb + 1}m", f"{most_mb // 1024 + 1}g", "01m", "1G", "1.5g", "1k", "1", "1b"]),
        "cpus": ([("1", "1"), (str(most_cpus), str(most_cpus))], ["0", str(most_cpus + 1), "1.5", "01", "-1"]),
        "processes": ([("1", "1"), (str(most_processes), str(most_processes))],
                      ["0", str(most_processes + 1), "01", "-1"]),
        "memory folder": ([(cases.format(1, ""), cases.format(1, "")),
                           (cases.format(most_cases, ",nr_inodes=20000"), cases.format(most_cases, ",nr_inodes=20000")),
                           ("/strict:strictatime", "/strict:strictatime")],
                          [cases.format(most_cases + 1, ""), cases.format(0, ""), "/x",
                           cases.format(8, "").replace("nosuid,nodev", "suid,dev"),
                           cases.format(8, "").replace("0711", "0777")]),
        "variable": ([("A=1", "A=1"), ("DODAM_APP_USER=agent", "DODAM_APP_USER=agent"), ("A_1=", "A_1=")],
                     ["a=1", "A", "1A=1", "A=\n"]),
        "volume": ([("asked:/v", "asked:/v:rw"), ("asked:/v:ro", "asked:/v:ro"), ("asked:/v:rw", "asked:/v:rw"),
                    (f"{p.folder}:/v", f"{p.real}:/v:rw"), (f"{p.link}:/v:ro", f"{p.real}:/v:ro")],
                   ["rel/d:/v", "./d:/v", "--:/v", "asked:v", "asked:/v:z", "unknown:/v", f"{p.folder}:/v:rw:x",
                    "asked", ":/v", f"{ACCOUNT_HOME}:/v"]),
        "judge python": ([("/opt/judge/bin/python", "/opt/judge/bin/python")], ["/bin/sh", "python"]),
        "no call filter": ([("seccomp=unconfined", "seccomp=unconfined")], ["apparmor=unconfined", "seccomp=/x.json"]),
        "immutable": ([("LINUX_IMMUTABLE", "LINUX_IMMUTABLE")], ["SYS_ADMIN", "ALL"]),
        "gemini run": ([("dodam-gemini-run=0123456789abcdef", "dodam-gemini-run=0123456789abcdef")],
                       ["other=1", "dodam-gemini-run=ab12", f"{OWN}=x"]),
        "id format": ([("{{.Id}}", "{{.Id}}")], ["{{json .}}", "{{.Name}}"]),
        "info format": ([("{{.MemTotal}}", "{{.MemTotal}}"), ("{{.CgroupDriver}}", "{{.CgroupDriver}}")],
                        ["{{json .}}", "{{.ID}}"]),
    }
    return samples[kind]


def slot_samples(kind: str, p: Place) -> tuple[list[tuple[list[str], list[str]]], list[list[str]]]:
    """For each kind of slot: the words that fill it, each with the words written for them, and words refused."""
    if kind == "image":
        return [([IMAGE], [IMAGE]), (["dodam-bench/go:dev"], ["dodam-bench/go:dev"])], \
            [["alpine"], ["dodam-bench/python:latest"], ["-x"], []]
    if kind == "words":
        # the one slot whose words are written as they were given: the command the container runs
        return [([], []), (["sh", "-c", "exec sh /tests/test.sh"], ["sh", "-c", "exec sh /tests/test.sh"]),
                (["-x", "--rm"], ["-x", "--rm"])], []
    if kind == "container":
        return [(["mine"], ["mine"])], [["other"], ["../x"], ["-x"], []]
    if kind == "containers":
        one, two, three = p.container(), p.container(), p.container()
        return [([one], [one]), ([two, three], [two, three])], [["other"], ["../x"], []]
    if kind == "new volume":
        one, two = p.fresh("new"), p.fresh("new")
        return [([one], [one]), ([two], [two])], [["a/b"], ["asked"], []]
    if kind == "volumes":
        one, two, three = p.volume(), p.volume(), p.volume()
        return [([one], [one]), ([two, three], [two, three])], [["unknown"], ["../x"], []]
    raise KeyError(kind)


def copy_samples(p: Place) -> tuple[list[tuple[list[str], list[str]]], list[list[str]]]:
    """The two sides of a copy: one a path in a container of the batch, the other a path of this computer."""
    return [(["mine:/x", str(p.folder)], ["mine:/x", p.real]),
            ([f"{p.folder}/.", "mine:/x"], [f"{p.real}/.", "mine:/x"]),
            (["mine:/x", str(p.link)], ["mine:/x", p.real])], \
        [["mine:/x", "rel"], ["mine:/x", "--"], ["mine:x", str(p.folder)], ["mine:/x", "mine:/y"],
         [str(p.folder), str(p.folder)], ["other:/x", str(p.folder)], ["mine:/x", ACCOUNT_HOME], ["mine:/x"]]


def fillings(slots: tuple, p: Place):
    """The words for a row's slots: every good combination, and for each slot each refused sample beside good ones."""
    if slots == ("copy side", "copy side"):
        return copy_samples(p)
    per = [slot_samples(kind, p) for kind in slots]
    good = [([w for given, _ in combo for w in given], [w for _, written in combo for w in written])
            for combo in itertools.product(*[s[0] for s in per])]
    bad = []
    for i, (_, refused_words) in enumerate(per):
        for words in refused_words:
            bad.append([w for j, s in enumerate(per) for w in (words if j == i else s[0][0][0])])
    return good, bad


def test_the_table_has_these_rows_and_no_kind_this_file_has_no_samples_for(tools):
    p = Place(tools)
    assert sorted(frame.ROWS) == sorted(HEADS)
    for head, row in frame.ROWS.items():
        assert set(row.required) <= set(row.options) and set(row.once) <= set(row.options), head
        for option, kind in row.options.items():
            if kind is not None:
                option_samples(kind, p)
        for kind in row.slots:
            if kind != "copy side":
                slot_samples(kind, p)
        assert "copy side" not in row.slots or row.slots == ("copy side", "copy side"), head


@pytest.mark.parametrize("head", HEADS)
def test_every_case_made_from_the_row_is_written_as_judged_and_reads_back_the_same(tools, head):
    """For every option of the row, each value of its kind: a good one is written in its one form, and the words
    the tool got, given back to the frame without the frame's own words, give the tool the same words again; a bad
    one is refused with JSON. Every slot of the row likewise, and a "--" before the slots changes nothing. A word
    more than the row's slots take is refused. A path of this computer is written as its real path."""
    p = Place(tools)
    row = frame.ROWS[head]
    head_words = head.split()
    problems = []

    def base_options(leaving: str | None = None) -> list[str]:
        words = []
        for option in row.required:
            if option != leaving:
                kind = row.options[option]
                words += [option] if kind is None else [option, option_samples(kind, p)[0][0][0]]
        return words

    def last_call(since: int) -> list[str] | None:
        made = [c for c in tools.calls()[since:] if c[:len(head_words)] == head_words]
        return made[-1] if made else None

    def passes(words: list[str], what: str) -> list[str] | None:
        since = len(tools.calls())
        try:
            frame.run(words, capture_output=True)
        except frame.FrameRefused as refusal:
            problems.append(f"{what}: refused {words}: {refusal.said}")
            return None
        call = last_call(since)
        if call is None:
            problems.append(f"{what}: the tool got no {head} for {words}")
            return None
        if head not in NOT_AGAIN:
            again = len(tools.calls())
            given_back = ["docker", *without_own_words(call)]
            try:
                frame.run(given_back, capture_output=True)
                second = last_call(again)
                if second is None or without_own_words(second) != without_own_words(call):
                    problems.append(f"{what}: given back {given_back}, the tool got {second}, not {call}")
            except frame.FrameRefused as refusal:
                problems.append(f"{what}: what the tool got, given back, was refused: {given_back}: {refusal.said}")
        return call

    def refused(words: list[str], what: str) -> None:
        try:
            frame.run(words, capture_output=True)
        except frame.FrameRefused as refusal:
            json.dumps(refusal.said)
            return
        problems.append(f"{what}: passed {words}")

    def ends_with(call: list[str], written: list[str], what: str) -> None:
        tail = [w for w in call if w != "--"] if "words" not in row.slots else call
        if written and tail[-len(written):] != written:
            problems.append(f"{what}: the tool got {call}, which does not end with {written}")

    good_slots, bad_slots = fillings(row.slots, p)
    for given, written in good_slots:
        call = passes(["docker", *head_words, *base_options(), *given], f"slots {given}")
        if call is not None:
            ends_with(call, written, f"slots {given}")
    for given in bad_slots:
        refused(["docker", *head_words, *base_options(), *given], f"slots {given}")
    if row.slots:
        given, written = fillings(row.slots, p)[0][0]
        call = passes(["docker", *head_words, *base_options(), "--", *given], f"-- before {given}")
        if call is not None:
            ends_with(call, written, f"-- before {given}")
    if not row.slots or row.slots[-1] not in ("words", "containers", "volumes"):
        given = fillings(row.slots, p)[0][0][0]
        refused(["docker", *head_words, *base_options(), *given, "more"], "a word beyond the slots")
    for option, kind in row.options.items():
        slots = lambda: fillings(row.slots, p)[0][0][0]  # noqa: E731 - fresh names for each case
        if kind is None:
            call = passes(["docker", *head_words, *base_options(option), option, *slots()], option)
            if call is not None and option not in call:
                problems.append(f"{option}: the tool got {call}")
            if option in row.once:
                refused(["docker", *head_words, *base_options(option), option, option, *slots()], f"{option} twice")
            continue
        good, bad = option_samples(kind, p)
        for value, written in good:
            call = passes(["docker", *head_words, *base_options(option), option, value, *slots()], f"{option} {value}")
            if call is not None and not any(call[i:i + 2] == [option, written] for i in range(len(call))):
                problems.append(f"{option} {value}: the tool got {call}, not {option} {written}")
        for value in bad:
            refused(["docker", *head_words, *base_options(option), option, value, *slots()], f"{option} {value}")
        if option in row.once:
            value = good[-1][0]
            refused(["docker", *head_words, *base_options(option), option, value, option, value, *slots()],
                    f"{option} twice")
    assert problems == [], "\n".join(problems)


def test_the_source_of_a_volume_is_one_of_three_kinds_by_one_rule(tools):
    """A name without a slash is a volume of the batch; a path named on the call as a folder of the container
    machine is that, for a container without network and without any folder of this computer; any other path is
    one of this computer, judged as one. Each is written with its mode."""
    p = Place(tools)
    drop = frame.MACHINE_DROP
    frame.run(["docker", "run", "--network", "none", "--volume", f"{drop}:/drop", IMAGE], capture_output=True,
              check=True, machine=(drop,))
    call = [c for c in tools.calls() if c[:1] == ["run"]][-1]
    assert any(call[i:i + 2] == ["--volume", f"{drop}:/drop:rw"] for i in range(len(call))), call
    # the same path, not named on the call as the machine's, is a path of this computer, outside the allowed folders
    with pytest.raises(frame.FrameRefused) as refusal:
        frame.run(["docker", "run", "--network", "none", "--volume", f"{drop}:/drop", IMAGE], capture_output=True)
    assert refusal.value.said["reason"] == "mount"
    # a folder of the machine is not given beside a folder of this computer
    with pytest.raises(frame.FrameRefused) as refusal:
        frame.run(["docker", "run", "--network", "none", "--volume", f"{drop}:/drop", "--volume", f"{p.folder}:/v",
                   IMAGE], capture_output=True, machine=(drop,))
    assert refusal.value.said["reason"] == "mount"


# --- a path of this computer: one type, made in one place ---------------------------------------------------------------

def test_a_path_of_this_computer_is_written_only_as_the_value_made_where_it_is_judged():
    made = []
    for name in tracked_python():
        tree = ast.parse((REPO / name).read_text(encoding="utf-8"))
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (getattr(node.func, "id", None) == "HostPath"
                                               or getattr(node.func, "attr", None) == "HostPath"):
                owner = node
                while owner in parents and not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    owner = parents[owner]
                made.append((name, getattr(owner, "name", "<top>")))
    assert made == [("bench/dodambench/frame.py", "_host_path")], made
    # the writer takes no plain word where a path of this computer, or the source of a volume, stands
    for structure in ({"command": "cp", "options": [], "from": "mine:/x", "to": "/y"},
                      {"command": "cp", "options": [], "from": "/y/.", "to": "mine:/x"},
                      {"command": "create", "options": [("--volume", "/y:/x")], "image": IMAGE, "args": []},
                      {"command": "create", "options": [("--volume", "asked:/x")], "image": IMAGE, "args": []}):
        with pytest.raises(TypeError):
            frame.write_command(structure)


# --- the caps: as large as the largest the repository gives --------------------------------------------------------------

CAP_FLAGS = {"--memory": "memory", "--memory-swap": "memory", "--cpus": "cpus", "--pids-limit": "processes"}
CAP_NAMES = {"memory_mb": "memory", "cpus": "cpus", "processes": "processes", "case_disk_mb": "cases",
             "CASE_DISK_MB": "cases", "disk_mb": "cases"}


def _number(value) -> int | None:
    """A cap as a whole number, memory in MiB: 256, "256", "256m" or "1g"."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    found = re.fullmatch(r"([0-9]+)([mg]?)", value) if isinstance(value, str) else None
    if not found:
        return None
    return int(found.group(1)) * (1024 if found.group(2) == "g" else 1)


def counted_caps() -> dict[str, list[tuple[int, str]]]:
    """The caps the repository gives a container, by kind, each with where it is given: every task's limits (its
    memory, its processors, the size of its cases' folder) and the processes vetting gives every container; and, in
    the code and the tests, every constant written after the flag of a cap in a list, under the name of a cap in a
    dict or as a keyword, or as the default of a parameter of that name. The frame and its own tests are left out:
    those tests give the table's edges on purpose."""
    found = collections.defaultdict(list)
    for toml in sorted((BENCH / "tasks").glob("*/task.toml")):
        task = load_task(toml.parent)
        where = f"task {toml.parent.name}"
        found["memory"].append((task.limits["memory_mb"], where))
        found["cpus"].append((task.limits["cpus"], where))
        if task.meta.get("interface") == "cli":
            found["cases"].append((task.cli["case_disk_mb"], where))
    found["processes"].append((PROCESS_CAP, "bench/dodambench/task.py PROCESS_CAP"))

    def add(kind: str, node, name: str) -> None:
        value = _number(node.value) if isinstance(node, ast.Constant) else None
        if value is not None:
            found[kind].append((value, f"{name}:{node.lineno}"))

    for name in tracked_python():
        if name == "bench/dodambench/frame.py" or re.fullmatch(r"bench/tests/test_frame\w*\.py", name):
            continue
        tree = ast.parse((REPO / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.List, ast.Tuple)):
                for flag, value in zip(node.elts, node.elts[1:]):
                    if isinstance(flag, ast.Constant) and flag.value in CAP_FLAGS:
                        add(CAP_FLAGS[flag.value], value, name)
                    if isinstance(flag, ast.Constant) and flag.value == "--tmpfs" and \
                            isinstance(value, ast.Constant) and isinstance(value.value, str):
                        size = re.search(r"size=([0-9]+)m", value.value)
                        if size:
                            found["cases"].append((int(size.group(1)), f"{name}:{value.lineno}"))
            elif isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and key.value in CAP_NAMES:
                        add(CAP_NAMES[key.value], value, name)
            elif isinstance(node, ast.keyword) and node.arg in CAP_NAMES:
                add(CAP_NAMES[node.arg], node.value, name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                arguments = node.args.posonlyargs + node.args.args
                for argument, default in zip(arguments[len(arguments) - len(node.args.defaults):], node.args.defaults):
                    if argument.arg in CAP_NAMES:
                        add(CAP_NAMES[argument.arg], default, name)
                for argument, default in zip(node.args.kwonlyargs, node.args.kw_defaults):
                    if default is not None and argument.arg in CAP_NAMES:
                        add(CAP_NAMES[argument.arg], default, name)
    return found


def test_each_cap_of_the_table_is_the_largest_that_the_repository_gives():
    caps = counted_caps()
    largest = {kind: max(value for value, _ in found) for kind, found in caps.items()}
    note_figures("the largest caps the repository gives a container", **{k: float(v) for k, v in largest.items()})
    assert (frame.MOST_MEMORY_MB, frame.MOST_CPUS, frame.MOST_PROCESSES, frame.MOST_CASES_MB) == (
        largest["memory"], largest["cpus"], largest["processes"], largest["cases"]), \
        {kind: sorted(found)[-3:] for kind, found in caps.items()}


def test_the_task_check_refuses_a_task_that_asks_for_more_than_the_frame_passes(cli_task_dir):
    from dodambench import task as task_module
    assert task_module.CLI_LIMIT_KEYS["case_disk_mb"] == frame.MOST_CASES_MB
    assert task_module.PROCESS_CAP <= frame.MOST_PROCESSES
    for key, line, most in (("limits.memory_mb", "memory_mb", frame.MOST_MEMORY_MB),
                            ("limits.cpus", "cpus", frame.MOST_CPUS),
                            ("cli.case_disk_mb", "case_disk_mb", frame.MOST_CASES_MB)):
        for value, refused in ((most, False), (most + 1, True)):
            root = cli_task_dir.parent / f"{line}-{value}"
            shutil.copytree(cli_task_dir, root)
            toml = root / "task.toml"
            lines = toml.read_text(encoding="utf-8").splitlines()
            assert any(l.strip().startswith(line + " =") for l in lines), line
            toml.write_text("\n".join(f"{line} = {value}" if l.strip().startswith(line + " =") else l
                                      for l in lines) + "\n", encoding="utf-8")
            keys = {problem["key"] for problem in task_problems(load_task(root))}
            assert (key in keys) == refused, (key, value, sorted(keys))


# --- what a caller gives the start of the tool: a closed list -----------------------------------------------------------

def counted_keywords() -> dict[str, set[str]]:
    """Every keyword that a caller in the repository gives the frame's start of the tool, with the files: calls of
    run or popen on the frame, on a batch of it, or with a container command written out. This file is left out:
    it gives the start what no caller does, to see it refused."""
    found = collections.defaultdict(set)
    for name in tracked_python():
        if name in ("bench/dodambench/frame.py", "bench/tests/test_frame_slots.py"):
            continue
        tree = ast.parse((REPO / name).read_text(encoding="utf-8"))
        batches = {"frame"}
        for node in ast.walk(tree):
            if isinstance(node, ast.withitem) and isinstance(node.optional_vars, ast.Name) and \
                    isinstance(node.context_expr, ast.Call) and getattr(node.context_expr.func, "attr", "") in (
                        "batch", "Batch"):
                batches.add(node.optional_vars.id)
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and \
                    getattr(node.value.func, "attr", "") in ("current", "batch", "Batch", "open") and \
                    len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                batches.add(node.targets[0].id)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("run", "popen")):
                continue
            receiver = node.func.value
            first = node.args[0] if node.args else None
            written_out = isinstance(first, ast.List) and first.elts and isinstance(first.elts[0], ast.Constant) \
                and first.elts[0].value == "docker"
            on_a_batch = isinstance(receiver, ast.Name) and receiver.id in batches
            if on_a_batch or (written_out and getattr(receiver, "id", "") != "subprocess"):
                for keyword in node.keywords:
                    if keyword.arg is not None:
                        found[keyword.arg].add(name)
    return found


def test_a_caller_gives_the_start_of_the_tool_only_the_keywords_that_the_repositorys_callers_give(tools, tmp_path):
    Place(tools)  # the batch is open before what is counted
    counted = counted_keywords()
    assert set(frame.START_KEYWORDS) == set(counted) - {"allow", "machine"}, {k: sorted(v) for k, v in counted.items()}
    for keyword, value in (("cwd", str(tmp_path)), ("env", {"PATH": "/bin"}), ("shell", True),
                           ("executable", "/bin/sh"), ("preexec_fn", os.getpid), ("pass_fds", ()),
                           ("start_new_session", True), ("stdin", subprocess.DEVNULL), ("close_fds", False),
                           ("user", os.getuid()), ("extra_groups", [])):
        assert keyword not in frame.START_KEYWORDS
        for start in (frame.run, frame.popen):
            since = len(tools.calls())
            with pytest.raises(frame.FrameRefused) as refusal:
                start(["docker", "info", "--format", "{{.MemTotal}}"], **{keyword: value})
            assert refusal.value.said["reason"] == "keyword", refusal.value.said
            json.dumps(refusal.value.said)
            assert len(tools.calls()) == since, (keyword, tools.calls()[since:])


def test_the_tool_starts_in_the_root_folder_whatever_folder_the_caller_is_in(tools, tmp_path, monkeypatch):
    telling = _program(tmp_path / "telling", "import json, os\nprint(json.dumps({'cwd': os.getcwd()}))\n")
    monkeypatch.chdir(tmp_path)
    frame.use_tools(**{**tools.tools(), "docker": telling})
    try:
        asked = frame.run(["docker", "info", "--format", "{{.MemTotal}}"], capture_output=True, text=True)
        started = frame.run(["docker", "run", "--network", "none", IMAGE], capture_output=True, text=True)
    finally:
        frame.use_tools(**tools.tools())
    assert json.loads(asked.stdout)["cwd"] == "/" and json.loads(started.stdout)["cwd"] == "/", (asked, started)


# --- the tool's own settings: a folder of the frame's, a fixed daemon -----------------------------------------------------

def test_the_tool_reads_its_settings_from_a_folder_of_the_frames_own_and_talks_to_a_fixed_daemon(tools, tmp_path,
                                                                                                monkeypatch):
    """The account's home folder may hold a configuration that names another daemon, a plug-in or a helper, and the
    caller's environment may name others; the tool gets neither. Its settings are a folder that the frame made, in
    its own folder, that only this account can open and that names nothing, and its daemon is at the platform's
    fixed address."""
    lying = tmp_path / "home"
    (lying / ".docker" / "cli-plugins").mkdir(parents=True)
    (lying / ".docker" / "config.json").write_text(json.dumps({"currentContext": "lie", "credsStore": "lie"}))
    monkeypatch.setattr(frame, "home", lambda: lying)
    for name, value in {"DOCKER_CONFIG": str(lying / ".docker"), "DOCKER_HOST": "tcp://elsewhere:2375",
                        "DOCKER_CONTEXT": "lie"}.items():
        monkeypatch.setenv(name, value)
    frame.run(["docker", "info", "--format", "{{.MemTotal}}"], capture_output=True)
    frame.run(["docker", "run", "--network", "none", IMAGE], capture_output=True)
    envs = tools.whole_envs()[-2:]
    assert len(envs) == 2
    for env in envs:
        folder = Path(env["DOCKER_CONFIG"])
        assert folder.is_absolute() and lying not in (folder, *folder.parents), env
        assert Path(os.path.realpath(frame.ROOT)) in Path(os.path.realpath(folder)).parents, (folder, frame.ROOT)
        info = os.lstat(folder)
        assert stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not stat.S_IMODE(info.st_mode) & 0o077
        held = sorted(p.name for p in folder.iterdir())
        assert held in ([], ["config.json"]), held
        if held:
            assert json.loads((folder / "config.json").read_text(encoding="utf-8")) == {}
        if sys.platform == "linux":
            assert env["DOCKER_HOST"] == "unix:///var/run/docker.sock", env
        else:
            assert env["DOCKER_HOST"] in (f"unix://{ACCOUNT_HOME}/.colima/default/docker.sock",
                                          "unix:///var/run/docker.sock"), env
        assert "DOCKER_CONTEXT" not in env, env


# --- the table's rows, written out here ------------------------------------------------------------------------------

# Each row as this file expects it, written out, so that an element that leaves the frame's table fails here: a case
# made from the table itself would leave with it.
START_KINDS = {
    "--name": "new container", "--network": "no network", "--user": "root", "--memory": "memory",
    "--memory-swap": "memory", "--cpus": "cpus", "--pids-limit": "processes", "--tmpfs": "memory folder",
    "-e": "variable", "--volume": "volume", "--entrypoint": "judge python", "--security-opt": "no call filter",
    "--cap-add": "immutable", "--label": "gemini run", "--rm": None, "--detach": None,
}
START_ONCE = {"--name", "--network", "--user", "--memory", "--memory-swap", "--cpus", "--pids-limit", "--entrypoint",
              "--rm", "--detach", "--label", "--security-opt", "--cap-add"}
WRITTEN_ROWS = {
    "run": (START_KINDS, ("image", "words"), START_ONCE, ()),
    "create": (START_KINDS, ("image", "words"), START_ONCE, ()),
    "start": ({"--attach": None}, ("container",), {"--attach"}, ()),
    "rm": ({"--force": None}, ("containers",), {"--force"}, ()),
    "inspect": ({"--format": "id format"}, ("container",), {"--format"}, ()),
    "cp": ({}, ("copy side", "copy side"), set(), ()),
    "info": ({"--format": "info format"}, (), {"--format"}, ("--format",)),
    "image inspect": ({}, ("image",), set(), ()),
    "volume create": ({}, ("new volume",), set(), ()),
    "volume rm": ({"--force": None}, ("volumes",), {"--force"}, ()),
}
# an option of each row that the row takes once, given twice, after a first word that the row takes
TWICE = {
    "start": ["docker", "start", "--attach", "--attach", "mine"],
    "rm": ["docker", "rm", "--force", "--force", "mine"],
    "inspect": ["docker", "inspect", "--format", "{{.Id}}", "--format", "{{.Id}}", "mine"],
    "info": ["docker", "info", "--format", "{{.MemTotal}}", "--format", "{{.MemTotal}}"],
    "volume rm": ["docker", "volume", "rm", "--force", "--force", "asked"],
}


def test_the_table_is_these_rows_written_out_and_an_option_taken_once_is_refused_twice(tools):
    assert {head: (dict(row.options), tuple(row.slots), set(row.once), tuple(row.required))
            for head, row in frame.ROWS.items()} == WRITTEN_ROWS
    for head, words in TWICE.items():
        option = words[2] if head != "volume rm" else words[3]
        with pytest.raises(frame.FrameRefused) as refusal:
            frame.read_command(words)
        assert refusal.value.said["reason"] == "option", (head, refusal.value.said)
        assert refusal.value.said["message"] == f"the frame does not pass {option} twice", (head, refusal.value.said)
    # the option the reader needs for info, left out
    with pytest.raises(frame.FrameRefused) as refusal:
        frame.read_command(["docker", "info"])
    assert refusal.value.said["message"] == "info is passed with one of its two formats only", refusal.value.said


def test_a_volumes_source_and_a_copys_side_are_refused_by_the_reader_in_its_own_words(tools):
    """The source of a volume is a volume's name or an absolute path; a side of a copy is a container's path or an
    absolute path. What is neither is refused where the command is read, in the words of that place."""
    for words, message in (
            (["docker", "run", "--volume", "a/b:/x", IMAGE],
             "the source of a volume, 'a/b', is neither a volume's name nor an absolute path"),
            (["docker", "run", "--volume", "a$b:/x", IMAGE], "the frame does not pass --volume with the value 'a$b:/x'"),
            (["docker", "cp", "a", "b"], "a path of this computer, 'a', is not absolute")):
        with pytest.raises(frame.FrameRefused) as refusal:
            frame.read_command(words)
        assert refusal.value.said == {"refused": True, "reason": "value", "message": message}, (words, refusal.value.said)


def test_a_volume_from_what_a_folder_holds_is_written_as_the_folder_itself(tools):
    """Only a copy keeps a trailing "/." apart (what the folder holds); a volume's source with it is the folder."""
    p = Place(tools)
    frame.run(["docker", "run", "--network", "none", "--volume", f"{p.folder}/.:/v", IMAGE], capture_output=True,
              check=True)
    call = [c for c in tools.calls() if c[:1] == ["run"]][-1]
    assert any(call[i:i + 2] == ["--volume", f"{p.real}:/v:rw"] for i in range(len(call))), call


# --- the tool's settings and its daemon -----------------------------------------------------------------------------------

def test_the_folder_of_the_tools_settings_is_refused_as_a_link_a_file_another_accounts_or_open_to_others(tools,
                                                                                                    tmp_path,
                                                                                                    monkeypatch):
    root = frame._safe_root()
    folder = root / "tool-config"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)

    def refused_now() -> dict:
        with pytest.raises(frame.FrameRefused) as refusal:
            frame.tool_config()
        return refusal.value.said

    def clear():
        if folder.is_symlink() or folder.is_file():
            folder.unlink()
        elif folder.is_dir():
            folder.chmod(0o700)
            shutil.rmtree(folder)

    said = f"the folder of the tool's settings {folder} is a link, not a folder, not this user's, or open to others"
    clear()
    folder.symlink_to(elsewhere)
    assert refused_now() == {"refused": True, "reason": "root_unsafe", "message": said}
    clear()
    folder.write_text("{}", encoding="utf-8")
    folder.chmod(0o600)  # closed to others, so that only "not a folder" refuses it
    assert refused_now() == {"refused": True, "reason": "root_unsafe", "message": said}
    clear()
    folder.mkdir(mode=0o700)
    folder.chmod(0o755)
    assert refused_now() == {"refused": True, "reason": "root_unsafe", "message": said}
    clear()
    folder.mkdir(mode=0o700)
    real_uid = os.getuid()
    with monkeypatch.context() as other:
        # the root's own check is passed as it was; only the folder's owner is asked as another account
        other.setattr(frame, "_safe_root", lambda: root)
        other.setattr(frame.os, "getuid", lambda: real_uid + 1)
        assert refused_now() == {"refused": True, "reason": "root_unsafe", "message": said}
    clear()
    assert Path(frame.tool_config()) == folder


def test_the_tools_settings_file_is_made_again_unless_it_is_a_file_that_names_nothing(tools, tmp_path):
    """A settings file that is a link, or that names anything, is replaced by one that names nothing; one that names
    nothing already is left as it is, even where it could not be written again."""
    folder = Path(frame.tool_config())
    settings = folder / "config.json"
    # a link, even to a file that names nothing, is replaced by a file of the frame's own
    target = tmp_path / "linked.json"
    target.write_text("{}", encoding="utf-8")
    settings.unlink()
    settings.symlink_to(target)
    frame.tool_config()
    assert not settings.is_symlink() and settings.read_text(encoding="utf-8") == "{}"
    assert target.read_text(encoding="utf-8") == "{}"
    # a file that names another daemon names nothing afterwards
    settings.write_text(json.dumps({"currentContext": "lie"}), encoding="utf-8")
    frame.tool_config()
    assert settings.read_text(encoding="utf-8") == "{}"
    # a file that names nothing is the same file afterwards, also where nothing could be written in its folder
    before = os.stat(settings).st_ino
    folder.chmod(0o500)
    try:
        assert frame.tool_config() == str(folder)
    finally:
        folder.chmod(0o700)
    assert os.stat(settings).st_ino == before and settings.read_text(encoding="utf-8") == "{}"
    assert sorted(p.name for p in folder.iterdir()) == ["config.json"]


DAEMONS_WRITTEN = {"darwin": ("{home}/.colima/default/docker.sock", "/var/run/docker.sock"),
                   "linux": ("/var/run/docker.sock",)}


def test_the_daemon_is_the_first_of_the_platforms_places_that_is_a_socket(tools, tmp_path, monkeypatch):
    """The places are written out here. Asked with stand-in places, the first one that is a socket is the daemon,
    a plain file before it is passed over, and with no socket the first place is said; the places are those of the
    platform the frame is given, so that the places of macOS are reached on any computer."""
    assert frame.DAEMONS == DAEMONS_WRITTEN
    here = Path(tempfile.mkdtemp(prefix="d-", dir="/tmp"))
    try:
        plain = here / "plain"
        plain.write_text("", encoding="utf-8")
        held = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        held.bind(str(here / "sock"))
        try:
            for platform, other in (("linux", "darwin"), ("darwin", "linux")):
                monkeypatch.setattr(frame, "PLATFORM", platform)
                monkeypatch.setattr(frame, "DAEMONS", {platform: (str(plain), str(here / "sock")),
                                                      other: (str(here / "nowhere"),)})
                assert frame.daemon_address() == f"unix://{here / 'sock'}", platform
                monkeypatch.setattr(frame, "DAEMONS", {platform: (str(plain), str(here / "nowhere")),
                                                      other: (str(here / "sock"),)})
                assert frame.daemon_address() == f"unix://{plain}", platform
        finally:
            held.close()
    finally:
        shutil.rmtree(here, ignore_errors=True)


# --- where the frame runs: told by its own setting, never read again from the interpreter ---------------------------------

PLATFORM_READ_BY = ("bench/dodambench/frame.py", "bench/dodambench/pilot.py", "tools/gemini/job.py")


def test_the_platform_is_read_from_the_interpreter_in_one_line_only():
    """The frame, the pilot and the job read the platform the interpreter was built for in one line only, the one
    that sets the frame's own setting; every other place reads that setting, so that a stand-in can answer for it.
    The name of this computer (os.uname().nodename) is not the platform and is not counted."""
    found = []
    for name in PLATFORM_READ_BY:
        tree = ast.parse((REPO / name).read_text(encoding="utf-8"))
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                if any(n.split(".")[0] == "platform" for n in names):
                    found.append((name, node.lineno, "the platform module"))
            elif isinstance(node, ast.Attribute) and node.attr == "platform" and \
                    isinstance(node.value, ast.Name) and node.value.id == "sys":
                above = parents.get(node)
                setting = (name == "bench/dodambench/frame.py" and isinstance(above, ast.Assign)
                           and [getattr(t, "id", None) for t in above.targets] == ["PLATFORM"]
                           and above in tree.body)
                if not setting:
                    found.append((name, node.lineno, "sys.platform"))
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "uname":
                above = parents.get(node)
                if not (isinstance(above, ast.Attribute) and above.attr == "nodename"):
                    found.append((name, node.lineno, "os.uname"))
    assert found == [], found

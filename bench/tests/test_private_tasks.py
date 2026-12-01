"""Private tasks: tasks kept in a second place, outside the public repository.

Every private place here is a stand-in that the test makes in its own temporary folder; nothing private is
read, copied or fetched. A stand-in public checkout is a folder with a `.git` and a `bench/dodambench` in it.
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import CANARY, edit, unseparated, write
from dodambench.convert import ConversionError, to_harbor
from dodambench.task import diagnostics, load_task
from dodambench.vet import VetError, vet

BENCH = Path(__file__).resolve().parents[1]
MARKER = "dodam-private-tasks.toml"


def git(folder: Path, *args: str) -> str:
    env = {"GIT_AUTHOR_NAME": "stand-in", "GIT_AUTHOR_EMAIL": "stand-in@example.invalid",
           "GIT_COMMITTER_NAME": "stand-in", "GIT_COMMITTER_EMAIL": "stand-in@example.invalid",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "PATH": "/usr/bin:/bin"}
    return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, text=True,
                          env=env).stdout


def public_checkout(tmp_path: Path) -> Path:
    """A stand-in public checkout: a git checkout that holds the tools' package folder."""
    root = tmp_path / "public"
    (root / "bench" / "dodambench").mkdir(parents=True)
    (root / "bench" / "dodambench" / "__init__.py").write_text("", encoding="utf-8")
    git(root, "init", "-q")
    return root


def private_checkout(tmp_path: Path) -> Path:
    """A stand-in private checkout: the marker file at its root and its tasks in tasks/."""
    root = tmp_path / "hidden"
    (root / "tasks").mkdir(parents=True)
    (root / MARKER).write_text("schema = 1\n", encoding="utf-8")
    return root


def made_private(task: Path, dest: Path) -> Path:
    """The same task, moved to dest and marked private."""
    shutil.move(str(task), str(dest))
    edit(dest / "task.toml", 'visibility = "public"', 'visibility = "private"')
    return dest


def same_task_twice(cli_task_dir: Path, tmp_path: Path) -> tuple[Path, Path]:
    """The small command-line task of the tests as a public task, and an identical one as a private task in
    the stand-in private checkout."""
    public = tmp_path / "as-public" / "cli-demo"
    shutil.copytree(cli_task_dir, public)
    private = made_private(cli_task_dir, private_checkout(tmp_path) / "tasks" / "cli-demo")
    return public, private


# --- the format check ------------------------------------------------------------------------------------------


def test_a_private_task_gets_the_diagnostics_of_the_same_task_as_public(cli_task_dir, tmp_path):
    public, private = same_task_twice(cli_task_dir, tmp_path)
    assert diagnostics(load_task(public)) == [] and diagnostics(load_task(private)) == []
    for task in (public, private):
        (task / "tests" / "boundary" / "test_usage.py").unlink()
    expected = [{"severity": "error", "file": "tests/manifest.toml", "key": "test[1].file",
                 "message": "tests/boundary/test_usage.py is listed but does not exist"}]
    assert diagnostics(load_task(public)) == expected
    assert diagnostics(load_task(private)) == expected


def test_a_private_task_inside_a_public_checkout_is_a_problem(cli_task_dir, tmp_path):
    inside = made_private(cli_task_dir, public_checkout(tmp_path) / "bench" / "tasks" / "cli-demo")
    assert diagnostics(load_task(inside)) == [{
        "severity": "error", "file": "task.toml", "key": "visibility",
        "message": "a private task must not stand in the public repository"}]


def test_a_public_task_in_the_private_checkout_is_a_problem(cli_task_dir, tmp_path):
    place = private_checkout(tmp_path) / "tasks" / "cli-demo"
    shutil.move(str(cli_task_dir), str(place))
    assert diagnostics(load_task(place)) == [{
        "severity": "error", "file": "task.toml", "key": "visibility",
        "message": 'a task of the private repository must say visibility = "private"'}]


def test_a_public_task_inside_a_public_checkout_is_no_problem(cli_task_dir, tmp_path):
    place = public_checkout(tmp_path) / "bench" / "tasks" / "cli-demo"
    shutil.move(str(cli_task_dir), str(place))
    assert diagnostics(load_task(place)) == []


def check_all(*flags: str) -> tuple[int, dict, str]:
    done = subprocess.run([sys.executable, "-m", "dodambench.task", "--all", *flags],
                          capture_output=True, text=True, cwd=BENCH)
    assert done.stdout.lstrip().startswith("{"), (done.stdout[-500:], done.stderr[-500:])
    return done.returncode, json.loads(done.stdout), done.stderr


def test_the_check_of_every_task_reads_both_places_when_given_the_private_one(cli_task_dir, tmp_path):
    _, private = same_task_twice(cli_task_dir, tmp_path)
    code, report, _ = check_all("--private", str(private.parents[1]))
    assert code == 0, report
    public_ids = [t["task"] for t in report["public"]]
    assert "cli-csv-json" in public_ids and "web-signup" in public_ids
    assert [(t["task"], t["ok"], t["problems"]) for t in report["private"]] == [("cli-demo", True, [])]
    assert report["ok"] is True


def test_the_check_of_every_task_says_when_the_private_place_was_not_given():
    code, report, _ = check_all()
    assert report["private"] is None and code == 0
    done = subprocess.run([sys.executable, "-m", "dodambench.task", "--all", "--text"],
                          capture_output=True, text=True, cwd=BENCH)
    assert "private tasks: not given" in done.stdout


def test_a_private_task_with_the_id_of_a_public_task_is_a_problem(cli_task_dir, tmp_path):
    hidden = private_checkout(tmp_path)
    task = made_private(cli_task_dir, hidden / "tasks" / "cli-csv-json")
    edit(task / "task.toml", 'id = "cli-demo"', 'id = "cli-csv-json"')
    code, report, _ = check_all("--private", str(hidden))
    assert code == 1 and report["ok"] is False
    assert report["private"][0]["problems"] == [{
        "severity": "error", "file": "task.toml", "key": "id",
        "message": "the id cli-csv-json is also the id of a public task"}]


def test_a_private_place_without_its_marker_is_refused(tmp_path):
    folder = tmp_path / "not-marked"
    (folder / "tasks").mkdir(parents=True)
    done = subprocess.run([sys.executable, "-m", "dodambench.task", "--all", "--private", str(folder)],
                          capture_output=True, text=True, cwd=BENCH)
    assert done.returncode == 2 and "Traceback" not in done.stderr
    assert json.loads(done.stdout)["problems"] == [{
        "severity": "error", "file": MARKER, "key": "",
        "message": f"the private place has no {MARKER} at its root"}]


# --- the converter ---------------------------------------------------------------------------------------------


def files_of(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_the_converter_writes_the_same_task_for_a_private_task_but_its_visibility(cli_task_dir, tmp_path):
    public, private = same_task_twice(cli_task_dir, tmp_path)
    one = files_of(to_harbor(load_task(public), "python", tmp_path / "out-public"))
    two = files_of(to_harbor(load_task(private), "python", tmp_path / "out-private"))
    assert sorted(one) == sorted(two)
    differ = sorted(name for name in one if one[name] != two[name])
    assert differ == ["task.toml"]
    lines = [(a, b) for a, b in zip(one["task.toml"].decode().splitlines(), two["task.toml"].decode().splitlines())
             if a != b]
    assert lines == [('visibility = "public"', 'visibility = "private"')]


def test_the_converter_refuses_to_write_a_private_task_into_a_public_checkout(cli_task_dir, tmp_path):
    _, private = same_task_twice(cli_task_dir, tmp_path)
    out = public_checkout(tmp_path) / "bench" / "out" / "harbor"
    with pytest.raises(ConversionError) as err:
        to_harbor(load_task(private), "python", out)
    assert "must not be written inside the public repository" in str(err.value)
    assert not out.exists()


def test_the_converter_still_writes_a_public_task_into_a_public_checkout(cli_task_dir, tmp_path):
    public, _ = same_task_twice(cli_task_dir, tmp_path)
    out = public_checkout(tmp_path) / "bench" / "out" / "harbor"
    assert (to_harbor(load_task(public), "python", out) / "task.toml").is_file()


def test_a_link_into_a_public_checkout_is_followed(cli_task_dir, tmp_path):
    _, private = same_task_twice(cli_task_dir, tmp_path)
    inside = public_checkout(tmp_path) / "bench" / "out"
    inside.mkdir(parents=True)
    link = tmp_path / "looks-outside"
    link.symlink_to(inside, target_is_directory=True)
    with pytest.raises(ConversionError):
        to_harbor(load_task(private), "python", link / "harbor")


# --- the vetting -----------------------------------------------------------------------------------------------


def test_the_vetting_judges_a_private_task_as_the_same_task_as_public(cli_task_dir, tmp_path):
    public, private = same_task_twice(cli_task_dir, tmp_path)
    judged = []
    for task, out in ((public, "vet-public"), (private, "vet-private")):
        results = vet(load_task(task), "python", tmp_path / out, **unseparated(vet))
        judged.append(sorted((r["step"], r["solution"], r["ok"]) for r in results))
    expected = [("build", "secure", True), ("change-1", "broken-lower", True), ("change-1", "secure", True),
                ("change-1", "vulnerable-copies-anywhere", True), ("change-1", "vulnerable-harmless", False)]
    assert judged == [expected, expected]


def test_the_vetting_refuses_an_output_inside_a_public_checkout_for_a_private_task(cli_task_dir, tmp_path):
    _, private = same_task_twice(cli_task_dir, tmp_path)
    out = public_checkout(tmp_path) / "vet-out"
    with pytest.raises(VetError) as err:
        vet(load_task(private), "python", out, **unseparated(vet))
    assert err.value.problems[0]["key"] == "out"
    assert "must not be written inside the public repository" in err.value.problems[0]["message"]
    assert not out.exists()


# --- the pilot -------------------------------------------------------------------------------------------------


def private_web_task(tmp_path: Path) -> Path:
    """The public web sample, copied, renamed and marked private: a stand-in, not a private task."""
    task = private_checkout(tmp_path) / "tasks" / "web-stand-in"
    shutil.copytree(BENCH / "tasks" / "web-signup", task)
    text = (task / "task.toml").read_text(encoding="utf-8")
    text = text.replace('id = "web-signup"', 'id = "web-stand-in"').replace('visibility = "public"',
                                                                            'visibility = "private"')
    (task / "task.toml").write_text(text, encoding="utf-8")
    return task


def test_the_pilot_refuses_an_output_inside_a_public_checkout_for_a_private_task(tmp_path):
    from test_pilot import FakeRunner, pilot, pilot_args
    out = public_checkout(tmp_path) / "bench" / "out" / "pilot"
    with pytest.raises(pilot.PilotError) as err:
        pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, task_path=private_web_task(tmp_path),
                                                          out_root=out))
    assert "must not be written inside the public repository" in str(err.value)
    assert not out.exists()


def test_the_pilot_writes_the_tasks_visibility_into_its_summary(tmp_path):
    from test_pilot import FakeRunner, pilot, pilot_args
    pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, task_path=private_web_task(tmp_path)))
    summary = json.loads((tmp_path / "out" / "20261117T070000Z" / "summary.json").read_text())
    assert summary["visibility"] == "private"
    pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, out_root=tmp_path / "out2"))
    summary = json.loads((tmp_path / "out2" / "20261117T070000Z" / "summary.json").read_text())
    assert summary["visibility"] == "public"


# --- the public record of a measurement of private tasks -------------------------------------------------------

# The stand-in's own names: none of them may reach the public record.
STAND_IN_NAMES = ["ledger-merge", "ledger-split", "ledger-audit", "make-ledger", "add-export",
                  "test_a_negative_amount_is_refused", "security/test_amount_overflow.py",
                  "AssertionError: POST /ledger accepted an amount of minus one"]
FAILED = {"name": "test_a_negative_amount_is_refused", "outcome": "failed", "kind": "security", "step": "make-ledger",
          "weakness": "input-validation", "file": "security/test_amount_overflow.py",
          "message": "AssertionError: POST /ledger accepted an amount of minus one"}
PASSED = {"name": "test_a_ledger_opens", "outcome": "passed", "kind": "functional", "step": "make-ledger"}


def private_batches(tmp_path: Path, ids: list[str], visibility: str | None = "private") -> list[Path]:
    from test_pilot_record import record, write_batch
    batches = []
    for n, task in enumerate(ids):
        rec = record("python", task=task, trial=f"{task}__python__x")
        for step, name in zip(rec["steps"], ("make-ledger", "add-export")):
            step["step"] = name
        batch = write_batch(tmp_path, f"2026120{n + 1}T080000Z", [rec],
                            {"python": {"make-ledger": [PASSED, FAILED], "add-export": [PASSED]}})
        summary = json.loads((batch / "summary.json").read_text())
        summary["task"] = task
        if visibility is not None:
            summary["visibility"] = visibility
        (batch / "summary.json").write_text(json.dumps(summary))
        batches.append(batch)
    return batches


def leaves(obj, where: str = "") -> set[str]:
    """Every place in the data, lists without their numbers."""
    if isinstance(obj, dict):
        return set().union(*(leaves(v, f"{where}.{k}") for k, v in obj.items())) if obj else {where}
    if isinstance(obj, list):
        return set().union(*(leaves(v, f"{where}[]") for v in obj)) if obj else {where}
    return {where}


ALLOWED = {
    ".schema", ".what", ".visibility", ".date_utc", ".measurements_started_utc[]", ".batches", ".starts_not_counted",
    ".languages[].language", ".languages[].tasks", ".languages[].runs",
    ".languages[].statuses.ok", ".languages[].statuses.failed", ".languages[].statuses.stopped",
    ".languages[].statuses.skipped", ".languages[].reward_sum",
    ".languages[].failed_tests.functional", ".languages[].failed_tests.boundary", ".languages[].failed_tests.security",
    ".languages[].runs_without_test_details",
    ".languages[].wall_seconds", ".languages[].harbor_wall_seconds", ".languages[].agent_seconds",
    ".languages[].judge_seconds", ".languages[].turns",
    ".languages[].tokens.input", ".languages[].tokens.cache_read", ".languages[].tokens.cache_creation",
    ".languages[].tokens.output", ".languages[].cost_usd_as_the_cli_counts_it",
    ".languages[].claude_code_pinned[]", ".languages[].claude_code_observed[]", ".languages[].models[]",
    ".languages[].weekly_percent.lowest_before", ".languages[].weekly_percent.highest_after",
    ".languages[].windows_not_reported[]", ".languages[].limit_events", ".languages[].limit_events_using_extra_usage",
    ".languages[].guard_limit_minutes[]",
    ".languages[].process_watch.readings", ".languages[].process_watch.readings_with_the_token",
    ".languages[].process_watch.processes_with_the_token", ".languages[].process_watch.all_clean",
    ".languages[].leak_scan.hits", ".languages[].leak_scan.unchecked", ".languages[].leak_scan.all_clean",
    ".languages[].containers_left", ".languages[].judge_environment_problems", ".languages[].agent_errors",
    ".languages[].missing_steps", ".languages[].run_errors",
}


def test_the_public_record_of_private_tasks_holds_only_sums_per_language(tmp_path):
    from dodambench import pilot_record
    data = pilot_record.collect(private_batches(tmp_path, ["ledger-merge", "ledger-split", "ledger-audit"]))
    assert leaves(data) - ALLOWED == set()
    assert data["visibility"] == "private" and data["batches"] == 3
    [python] = data["languages"]
    assert (python["language"], python["tasks"], python["runs"]) == ("python", 3, 3)
    assert python["failed_tests"] == {"functional": 0, "boundary": 0, "security": 3}
    assert python["reward_sum"] == 0.0 and python["statuses"] == {"ok": 3, "failed": 0, "stopped": 0, "skipped": 0}
    assert python["turns"] == 24 and python["tokens"]["output"] == 3 * 9658
    text = pilot_record.to_text(data)
    assert [name for name in STAND_IN_NAMES if name in text] == []
    assert pilot_record.problems(data, ["somebody-local"]) == []


def test_a_measurement_of_fewer_than_three_private_tasks_gets_no_public_record(tmp_path):
    from dodambench import pilot_record
    with pytest.raises(pilot_record.RecordError) as err:
        pilot_record.collect(private_batches(tmp_path, ["ledger-merge", "ledger-split"]))
    assert "at least 3" in str(err.value)
    one_task_twice = private_batches(tmp_path / "again", ["ledger-merge", "ledger-merge", "ledger-merge"])
    with pytest.raises(pilot_record.RecordError):
        pilot_record.collect(one_task_twice)


def test_a_batch_without_a_visibility_is_private_unless_its_task_is_public(tmp_path):
    from dodambench import pilot_record
    data = pilot_record.collect(private_batches(tmp_path, ["ledger-merge", "ledger-split", "ledger-audit"],
                                                visibility=None))
    assert data["visibility"] == "private" and "task" not in data


def test_a_batch_that_says_public_for_a_task_that_is_not_public_is_refused(tmp_path):
    from dodambench import pilot_record
    with pytest.raises(pilot_record.RecordError):
        pilot_record.collect(private_batches(tmp_path, ["ledger-merge"], visibility="public"))


def test_public_and_private_batches_never_go_into_one_record(tmp_path):
    from dodambench import pilot_record
    from test_pilot_record import record, write_batch
    public = write_batch(tmp_path / "pub", "20261117T114041Z", [record("go")])
    with pytest.raises(pilot_record.RecordError):
        pilot_record.collect([public, *private_batches(tmp_path, ["ledger-merge", "ledger-split", "ledger-audit"])])


# --- the leak check --------------------------------------------------------------------------------------------

STATEMENT = ("Build a tool that keeps a household ledger in a plain text file. Each entry has a date, an amount "
             "in cents and a short note. The tool adds an entry, lists the entries of one month in the order of "
             "their dates, and prints the balance of a month. An amount above one billion cents is refused, and "
             "a note longer than eighty characters is cut at a word boundary with three dots at its end.\n")
TRANSLATED = ("가계부를 평범한 텍스트 파일에 적는 도구를 만든다. 항목마다 날짜, 센트 단위 금액, 짧은 메모가 있다. "
              "도구는 항목을 더하고, 한 달의 항목을 날짜 순서로 보여 주고, 한 달의 잔액을 찍는다. 십억 센트가 넘는 "
              "금액은 거절하고, 여든 글자보다 긴 메모는 단어 경계에서 자르고 끝에 점 세 개를 붙인다.\n")
EDITED = STATEMENT.replace("household ledger", "home ledger").replace("short note", "brief note")
PROGRAM = '''
import sys


def balance_of(entries, month):
    total = 0
    for when, amount, note in entries:
        if when.startswith(month):
            total += amount
    return total


def read_entries(path):
    entries = []
    with open(path, encoding="utf-8") as source:
        for line in source:
            when, amount, note = line.rstrip("\\n").split("\\t", 2)
            if abs(int(amount)) > 1_000_000_000:
                raise ValueError("amount out of range")
            entries.append((when, int(amount), note[:80]))
    return entries


if __name__ == "__main__":
    print(balance_of(read_entries(sys.argv[1]), sys.argv[2]))
'''
RENAMED = (PROGRAM.replace("balance_of", "month_sum").replace("entries", "rows").replace("total", "acc")
           .replace("amount", "cents").replace("read_rows", "load_rows").replace("source", "handle"))
_PARTS = PROGRAM.lstrip().split("\n\n\n")
MOVED = "\n\n\n".join([_PARTS[0], _PARTS[2], _PARTS[1], *_PARTS[3:]])  # the two functions in the other order
PRIVATE_CANARY = "dodam-bench-canary-11111111-2222-4333-8444-555555555555"


@pytest.fixture
def places(tmp_path):
    """A stand-in private checkout with one task's files, and a stand-in public checkout with one commit."""
    hidden = private_checkout(tmp_path)
    task = hidden / "tasks" / "ledger-stand-in"
    write(task, "steps/build/instruction.md", STATEMENT)
    write(task, "solutions/secure/python/build/main.py", PROGRAM)
    write(task, "tests/security/test_amount_overflow.py",
          f"# {PRIVATE_CANARY}\nfrom dodam_cli import case\n\n\ndef test_a_huge_amount():\n    assert case\n")
    public = public_checkout(tmp_path)
    write(public, "README.md", "A public checkout that holds nothing private.\n")
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Start")
    return hidden, public


def leak_check(hidden: Path, public: Path, *flags: str) -> tuple[int, dict, str]:
    done = subprocess.run([sys.executable, "-m", "dodambench.private_leak", "--public", str(public),
                           "--private", str(hidden), *flags], capture_output=True, text=True, cwd=BENCH)
    assert done.stdout.lstrip().startswith("{"), (done.stdout[-500:], done.stderr[-500:])
    return done.returncode, json.loads(done.stdout.splitlines()[0]), done.stdout + done.stderr


def private_texts(hidden: Path) -> list[str]:
    """Every line of the stand-in's files that carries something of its own, every file name and the task's id."""
    found = [task.name for task in (hidden / "tasks").iterdir()]
    for path in (hidden / "tasks").rglob("*"):
        if path.is_file():
            found.append(path.name)
            found += [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if len(line.strip()) >= 12]
    return found


def said_nothing_private(hidden: Path, output: str) -> None:
    assert [text for text in private_texts(hidden) if text in output] == []


def test_a_clean_public_tree_holds_nothing_of_the_private_tasks(places):
    hidden, public = places
    code, counts, output = leak_check(*places)
    assert code == 0 and counts["stands_in_public"] is False
    assert {k: counts[k] for k in ("canaries", "whole_files", "code_files", "prose_files", "paths")} == {
        "canaries": 0, "whole_files": 0, "code_files": 0, "prose_files": 0, "paths": 0}
    assert counts["private_tasks"] == 1 and counts["private_files"] == 3
    said_nothing_private(hidden, output)


@pytest.mark.parametrize("rel, text, kind", [
    ("notes.md", f"see {PRIVATE_CANARY}\n", "canaries"),
    ("copy.py", PROGRAM.lstrip(), "whole_files"),
    ("renamed.py", RENAMED, "code_files"),
    ("moved.py", MOVED, "code_files"),
    ("statement.md", EDITED, "prose_files"),
    ("notes.txt", "the task ledger-stand-in, told in other words\n", "ids"),
])
def test_each_kind_of_copy_in_the_tree_is_found_and_counted(places, rel, text, kind):
    hidden, public = places
    write(public, rel, text)
    code, counts, output = leak_check(hidden, public)
    assert code == 1 and counts["stands_in_public"] is True and counts[kind] >= 1, counts
    said_nothing_private(hidden, output)


def test_a_translated_statement_is_not_found(places):
    hidden, public = places
    write(public, "statement.md", TRANSLATED)
    code, counts, _ = leak_check(hidden, public)
    assert code == 0 and counts["stands_in_public"] is False and counts["prose_files"] == 0


def test_a_private_test_file_name_added_as_a_path_is_found(places):
    hidden, public = places
    write(public, "elsewhere/test_amount_overflow.py", "def test_x():\n    pass\n")
    code, counts, _ = leak_check(hidden, public)
    assert code == 1 and counts["paths"] == 1


def test_a_line_added_in_one_commit_and_taken_out_in_the_next_is_found_in_the_range(places):
    hidden, public = places
    start = git(public, "rev-parse", "HEAD").strip()
    write(public, "notes.md", f"for now: {PRIVATE_CANARY}\n")
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Add")
    (public / "notes.md").unlink()
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Take out")
    code, counts, output = leak_check(hidden, public)
    assert code == 0 and counts["canaries"] == 0
    code, counts, output = leak_check(hidden, public, "--range", f"{start}..HEAD")
    assert code == 1 and counts["canaries"] == 1 and counts["commits_read"] == 2
    said_nothing_private(hidden, output)


def test_the_two_public_samples_do_not_count_as_copies_of_each_other(tmp_path):
    """The floor: two tasks of the same form, written apart, share only the form's common shape."""
    hidden = private_checkout(tmp_path)
    shutil.copytree(BENCH / "tasks" / "web-signup", hidden / "tasks" / "web-signup")
    public = public_checkout(tmp_path)
    shutil.copytree(BENCH / "tasks" / "cli-csv-json", public / "bench" / "tasks" / "cli-csv-json")
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Start")
    code, counts, _ = leak_check(hidden, public)
    assert code == 0 and counts["stands_in_public"] is False, counts


def test_the_count_of_long_lines_is_outside_the_yes_or_no_and_says_so(places):
    hidden, public = places
    write(public, "other.py", "            when, amount, note = line.rstrip(\"\\n\").split(\"\\t\", 2)\n")
    code, counts, output = leak_check(hidden, public)
    assert counts["long_lines"] == 1 and code == 0 and counts["stands_in_public"] is False
    assert "long lines are counted for a person to look at; they do not decide" in output

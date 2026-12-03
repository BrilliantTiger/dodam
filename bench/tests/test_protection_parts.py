"""The check that takes each protection out runs in parts, on machines of their own, at the same time.

These hold how the list is cut: every entry runs in exactly one part; an entry's part is the SHA-256 of its first
named test, so it never moves when others come in; a part that is malformed, empty or mixed with other ways of
choosing is refused or fails; each part first runs, with nothing taken out, exactly the tests its own entries name,
within a bound; and the workflow runs every part and gathers them under the one name main requires.
"""
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from conftest import note_room

BENCH = Path(__file__).resolve().parents[1]
CI = BENCH.parent / ".github" / "workflows" / "ci.yml"


def load_check():
    spec = importlib.util.spec_from_file_location("check_protections", BENCH / "experiments/check_protections.py")
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    return check


class Runs:
    """Stands in for the tests the tool starts: the run of the named tests with nothing taken out answers as told,
    and each entry the tool checks is written down instead of being broken."""

    def __init__(self, check, monkeypatch, entries=None, unbroken_code=0):
        self.unbroken, self.checked = [], []
        self.code = unbroken_code

        def run(command, **kwargs):
            self.unbroken.append((command, kwargs))
            said = "3 passed in 0.01s\n" if self.code == 0 else "1 failed, 2 passed in 0.01s\n"
            return subprocess.CompletedProcess(command, self.code, stdout=said, stderr="")

        def popen(*args, **kwargs):
            raise AssertionError("this way of choosing starts no process of its own")

        fake = types.SimpleNamespace(run=run, Popen=popen, TimeoutExpired=subprocess.TimeoutExpired,
                                     CompletedProcess=subprocess.CompletedProcess, PIPE=subprocess.PIPE,
                                     STDOUT=subprocess.STDOUT)
        monkeypatch.setattr(check, "subprocess", fake)

        def checked(protection):
            self.checked.append(protection["what"])
            return {"what": protection["what"], "verdict": "pinned", "seconds": 0.0, "tests": protection["tests"],
                    "pytest": "1 failed"}
        monkeypatch.setattr(check, "check", checked)
        if entries is not None:
            monkeypatch.setattr(check, "protections", lambda: [dict(entry) for entry in entries])


def entry(what, *tests):
    return {"what": what, "file": "dodambench/judge.py", "tests": list(tests), "change": [{"find": "x", "put": "y"}]}


# Each example's first test, and the part it belongs to, worked out by hand from the rule: the SHA-256 of the
# UTF-8 of the first named test, as written, read as one big-endian number, modulo the number of parts; the
# remainder 0 is part 1. The entries "one", "seven" and "eight" share no first test with each other but "one" and
# "eight" do; "four" has letters outside ASCII; "three" names a case.
EXAMPLES = [entry("one", "tests/test_a.py::test_one", "tests/test_b.py::test_one"),
            entry("two", "tests/test_a.py::test_two"),
            entry("three", "tests/test_b.py::test_two[case]"),
            entry("four", "tests/test_c.py::test_ünïcode"),
            entry("five", "tests/test_d.py::test_four"),
            entry("six", "tests/test_e.py::test_five"),
            entry("seven", "tests/test_f.py::test_six", "tests/test_a.py::test_one"),
            entry("eight", "tests/test_a.py::test_one")]
PARTS_OF_EXAMPLES = {
    2: {"one": 2, "two": 2, "three": 1, "four": 2, "five": 1, "six": 2, "seven": 1, "eight": 2},
    3: {"one": 3, "two": 1, "three": 1, "four": 2, "five": 1, "six": 2, "seven": 1, "eight": 3},
}


def parts_by_running(check, monkeypatch, entries, n):
    """Runs every part k/n of `entries` through the tool and gives, for each entry, the parts that checked it."""
    seen = {}
    for k in range(1, n + 1):
        runs = Runs(check, monkeypatch, entries)
        assert check.main(["--part", f"{k}/{n}"]) in (0, 1)
        for what in runs.checked:
            seen.setdefault(what, []).append(k)
    return seen


@pytest.mark.parametrize("n", sorted(PARTS_OF_EXAMPLES))
def test_each_example_runs_in_the_part_written_out_for_it(monkeypatch, n):
    check = load_check()
    seen = parts_by_running(check, monkeypatch, EXAMPLES, n)
    assert seen == {what: [part] for what, part in PARTS_OF_EXAMPLES[n].items()}


def test_an_entry_keeps_its_part_when_entries_come_in_before_it_and_after_it(monkeypatch):
    check = load_check()
    before = parts_by_running(check, monkeypatch, EXAMPLES, 3)
    assert sorted(before) == sorted(p["what"] for p in EXAMPLES)
    more = [entry("new first", "tests/test_0.py::test_new"), *EXAMPLES[:4], entry("new middle", "tests/test_m.py::x"),
            *EXAMPLES[4:], entry("new last", "tests/test_z.py::test_new", "tests/test_a.py::test_one")]
    after = parts_by_running(check, monkeypatch, more, 3)
    assert {what: after[what] for what in before} == before


def legs_in_the_workflow() -> list[str]:
    block = job_block("protection-parts")
    return re.findall(r"(?m)^          - (\S+)$", block)


@pytest.mark.parametrize("n", ["workflow", 2, 3, 4, 5])
def test_every_entry_of_the_list_runs_in_exactly_one_part_and_no_part_is_empty(monkeypatch, n):
    check = load_check()
    if n == "workflow":
        n = len(legs_in_the_workflow())
        assert n >= 2
    listed = [p["what"] for p in check.protections()]
    assert len(listed) == len(set(listed)) >= 300
    seen = {}
    for k in range(1, n + 1):
        runs = Runs(check, monkeypatch)
        assert check.main(["--part", f"{k}/{n}"]) == 0, f"part {k}/{n}"
        assert runs.checked, f"part {k}/{n} ran no entry"
        for what in runs.checked:
            seen.setdefault(what, []).append(k)
    assert sorted(seen) == sorted(listed)
    assert all(len(parts) == 1 for parts in seen.values()), {w: p for w, p in seen.items() if len(p) != 1}


def test_each_part_first_runs_exactly_the_tests_its_own_entries_name_with_nothing_taken_out_and_within_a_bound(monkeypatch):
    check = load_check()
    runs = Runs(check, monkeypatch, EXAMPLES)
    assert check.main(["--part", "1/3"]) == 0
    assert runs.checked == ["two", "three", "five", "seven"]
    assert len(runs.unbroken) == 1
    command, kwargs = runs.unbroken[0]
    assert command == [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_a.py::test_one",
                       "tests/test_a.py::test_two", "tests/test_b.py::test_two[case]", "tests/test_d.py::test_four",
                       "tests/test_f.py::test_six"]
    assert kwargs.get("cwd") == check.BENCH
    # 28 minutes: the whole list took up to 1,028 s on a runner, and a slower head of the same tests 1.42 times as long
    assert kwargs.get("timeout") == 1680, kwargs


def test_a_part_whose_tests_do_not_pass_with_nothing_taken_out_pins_nothing_and_fails(monkeypatch, capsys):
    check = load_check()
    runs = Runs(check, monkeypatch, EXAMPLES, unbroken_code=1)
    assert check.main(["--part", "2/3"]) == 1
    assert runs.checked == []
    said = json.loads(capsys.readouterr().out)
    assert (said.get("pinned"), said.get("part")) == (0, "2/3")
    assert [bad.get("what") for bad in said.get("not_pinned", [])] == ["the tests do not pass with every protection in place"]


def test_each_part_says_which_part_it_is_how_many_entries_it_ran_how_many_the_list_has_and_its_seconds(monkeypatch, capsys):
    check = load_check()
    Runs(check, monkeypatch, EXAMPLES)
    assert check.main(["--part", "3/3"]) == 0
    said = json.loads(capsys.readouterr().out)
    assert [said.get(key) for key in ("part", "protections", "list", "pinned", "not_pinned")] == ["3/3", 2, 8, 2, []]
    seconds = said.get("seconds")
    assert isinstance(seconds, dict) and set(seconds) == {"unbroken", "variants"}, said
    assert all(isinstance(value, (int, float)) and value >= 0 for value in seconds.values())


REFUSED = [
    (["--part"], "--part needs a part, written k/N, such as 2/3"),
    (["--part", "2"], "--part takes k/N, two whole numbers without leading zeros, such as 2/3, not '2'"),
    (["--part", "a/3"], "--part takes k/N, two whole numbers without leading zeros, such as 2/3, not 'a/3'"),
    (["--part", "02/3"], "--part takes k/N, two whole numbers without leading zeros, such as 2/3, not '02/3'"),
    (["--part", "2/3/4"], "--part takes k/N, two whole numbers without leading zeros, such as 2/3, not '2/3/4'"),
    (["--part", " 2/3"], "--part takes k/N, two whole numbers without leading zeros, such as 2/3, not ' 2/3'"),
    (["--part", "２/3"], "--part takes k/N, two whole numbers without leading zeros, such as 2/3, not '２/3'"),
    (["--part", "-1/3"], "--part takes k/N, two whole numbers without leading zeros, such as 2/3, not '-1/3'"),
    (["--part", "1\uff12/3"], "--part takes k/N, two whole numbers without leading zeros, such as 2/3, not '1\uff12/3'"),
    (["--part=2/3"], "unknown flag: '--part=2/3'"),
    (["--part", "1/0"], "--part k/N needs at least one part, and N is 0 in '1/0'"),
    (["--part", "0/3"], "--part k/N counts the parts from 1, and k is 0 in '0/3'"),
    (["--part", "4/3"], "--part k/N has no part above N, and k is above N in '4/3'"),
    (["--part", "1/3", "memory"], "--part chooses the entries by itself and takes no words to choose by: 'memory'"),
    (["memory", "--part", "1/3"], "--part chooses the entries by itself and takes no words to choose by: 'memory'"),
    (["--part", "1/3", "--second-lines"], "--part and --second-lines are two different checks: give one of them"),
    (["--second-lines", "--part", "1/3"], "--part and --second-lines are two different checks: give one of them"),
    (["--part", "1/3", "--part", "2/3"], "--part is given once"),
    (["--part", "1/3", "--parts"], "unknown flag: '--parts'"),
    (["--frobnicate"], "unknown flag: '--frobnicate'"),
    (["--second-lines", "memory"], "--second-lines takes nothing more: 'memory'"),
]


@pytest.mark.parametrize("argv, said", REFUSED, ids=[" ".join(argv) for argv, _ in REFUSED])
def test_a_wrong_way_of_asking_is_refused_in_its_own_words_and_nothing_runs(monkeypatch, capsys, argv, said):
    check = load_check()
    runs = Runs(check, monkeypatch, EXAMPLES)
    monkeypatch.setattr(check, "second_lines", lambda: pytest.fail("the second lines were checked"))
    assert check.main(argv) == 2
    out = capsys.readouterr()
    assert (out.err.strip().splitlines() or [""])[-1] == said
    assert out.out == ""
    assert runs.unbroken == [] and runs.checked == []


def test_a_part_that_holds_no_entry_fails_and_runs_nothing(monkeypatch, capsys):
    check = load_check()
    # "two" is in part 2 of 2 and in part 1 of 3 (the table above), so parts 1/2, 2/3 and 3/3 hold nothing
    for part in ("1/2", "2/3", "3/3"):
        runs = Runs(check, monkeypatch, [EXAMPLES[1]])
        assert check.main(["--part", part]) == 1, part
        assert runs.unbroken == [] and runs.checked == []
        out = capsys.readouterr()
        assert (out.err.strip().splitlines() or [""])[-1] == f"part {part} holds no entry of the list of 1: nothing is checked"
    runs = Runs(check, monkeypatch, [EXAMPLES[1]])
    assert check.main(["--part", "2/2"]) == 0 and runs.checked == ["two"]


def test_without_a_part_every_entry_is_checked_and_words_still_choose(monkeypatch):
    check = load_check()
    runs = Runs(check, monkeypatch, EXAMPLES)
    assert check.main([]) == 0
    assert runs.checked == [p["what"] for p in EXAMPLES]
    runs = Runs(check, monkeypatch, EXAMPLES)
    assert check.main(["thr", "SIX"]) == 0
    assert runs.checked == ["three", "six"]


def test_a_word_that_begins_with_one_dash_is_a_word_to_choose_by_and_no_flag(monkeypatch, capsys):
    check = load_check()
    runs = Runs(check, monkeypatch, [*EXAMPLES, entry("a -made-up one", "tests/test_g.py::test_dash")])
    assert check.main(["-made-up"]) == 0
    assert runs.checked == ["a -made-up one"]
    assert "unknown flag" not in capsys.readouterr().err


def test_the_second_lines_alone_are_the_check_of_the_second_lines(monkeypatch):
    check = load_check()
    runs = Runs(check, monkeypatch, EXAMPLES)
    called = []
    monkeypatch.setattr(check, "second_lines", lambda: called.append(True) or 0)
    assert check.main(["--second-lines"]) == 0
    assert called == [True] and runs.unbroken == [] and runs.checked == []


# --- the tool as the workflow runs it --------------------------------------------------------------------------------

WORK_TEST = '''from pathlib import Path


def test_a():
    assert (Path(__file__).resolve().parents[1] / "work.py").read_text(encoding="utf-8") == "a = 1\\n"
'''


@pytest.fixture
def small_bench(tmp_path):
    """A bench folder of one entry, with the tool's own file in it: the entry's test passes as the code is and fails
    with its variant in place. Its first test is in part 1 of 2, so part 2 of 2 holds nothing."""
    bench = tmp_path / "bench"
    (bench / "experiments").mkdir(parents=True)
    (bench / "tests").mkdir()
    (bench / "experiments" / "check_protections.py").write_bytes((BENCH / "experiments/check_protections.py").read_bytes())
    (bench / "work.py").write_text("a = 1\n", encoding="utf-8")
    (bench / "tests" / "test_work.py").write_text(WORK_TEST, encoding="utf-8")
    (bench / "experiments" / "protections.toml").write_text(
        '[[protection]]\nwhat = "made up"\nfile = "work.py"\ntests = ["tests/test_work.py::test_a"]\n'
        '[[protection.change]]\nfind = "a = 1\\n"\nput = "a = 2\\n"\n', encoding="utf-8")
    return bench


AS_THE_WORKFLOW = [
    (["--part", "1/1"], 0, "pinned", {"part": "1/1", "list": 1, "protections": 1, "pinned": 1, "not_pinned": []}),
    ([], 0, "pinned", {"protections": 1, "pinned": 1, "not_pinned": []}),
    (["--part", "2/2"], 1, "part 2/2 holds no entry of the list of 1: nothing is checked", None),
    (["--part"], 2, "--part needs a part, written k/N, such as 2/3", None),
    (["--part", "2"], 2, "--part takes k/N, two whole numbers without leading zeros, such as 2/3, not '2'", None),
]


@pytest.mark.parametrize("argv, code, said, summary", AS_THE_WORKFLOW, ids=[" ".join(a) or "nothing" for a, *_ in AS_THE_WORKFLOW])
def test_the_tool_run_as_the_workflow_runs_it_answers_by_its_exit_code_and_in_its_own_words(small_bench, argv, code, said, summary):
    """The tool's file, started as the workflow starts it, in a folder of one entry: what it returns, the last line it
    writes to its error output, and its summary. A tool that stops on an exception instead answers with another code
    and other words."""
    done = subprocess.run([sys.executable, "experiments/check_protections.py", *argv], cwd=small_bench,
                          capture_output=True, text=True, timeout=120)
    last = (done.stderr.strip().splitlines() or [""])[-1]
    assert (done.returncode, last.split()[0] if summary else last) == (code, said), done.stderr[-3000:]
    if summary is None:
        assert done.stdout == ""
    else:
        told = json.loads(done.stdout)
        assert {key: told.get(key) for key in summary} == summary, told


# --- a process that does not end -----------------------------------------------------------------------------------

HOLDING_TEST = '''import os, subprocess, sys

def test_leaves_a_descendant_that_holds_the_output():
    # the descendant inherits the output the tool reads (the ini turns pytest's capture off) and outlives the test
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    with open(os.environ["DODAM_TEST_HOLDERS"], "a", encoding="utf-8") as pids:
        pids.write(f"{child.pid}\\n")
'''


@pytest.fixture
def holding_bench(tmp_path, monkeypatch):
    """A bench folder of one entry whose test ends at once but leaves a process behind that keeps the output of the
    tests open for 30 seconds. Every such process is ended afterwards by the id it wrote down."""
    bench = tmp_path / "bench"
    (bench / "experiments").mkdir(parents=True)
    (bench / "tests").mkdir()
    (bench / "pytest.ini").write_text("[pytest]\naddopts = -s\n", encoding="utf-8")
    (bench / "work.py").write_text("a = 1\n", encoding="utf-8")
    (bench / "tests" / "test_hold.py").write_text(HOLDING_TEST, encoding="utf-8")
    (bench / "experiments" / "protections.toml").write_text(
        '[[protection]]\nwhat = "made up"\nfile = "work.py"\n'
        'tests = ["tests/test_hold.py::test_leaves_a_descendant_that_holds_the_output"]\n'
        '[[protection.change]]\nfind = "a = 1\\n"\nput = "a = 2\\n"\n', encoding="utf-8")
    holders = tmp_path / "holders"
    monkeypatch.setenv("DODAM_TEST_HOLDERS", str(holders))
    yield bench
    for line in (holders.read_text(encoding="utf-8").split() if holders.exists() else []):
        try:
            os.kill(int(line), signal.SIGKILL)
        except ProcessLookupError:
            pass


BOUND, MARGIN = 2, 10   # seconds: the bound the tool is given here, and what it may take beyond it to come back


def test_the_run_with_nothing_taken_out_is_given_up_at_its_bound_though_a_descendant_holds_the_output(holding_bench, monkeypatch, capsys):
    check = load_check()
    monkeypatch.setattr(check, "BENCH", holding_bench)
    monkeypatch.setattr(check, "HANGS", BOUND)
    monkeypatch.setattr(check, "UNBROKEN_HANGS", BOUND, raising=False)   # the bound of that run, made small here
    started = time.monotonic()
    code = check.main(["--part", "1/1"])
    took = time.monotonic() - started
    said = json.loads(capsys.readouterr().out)
    given_up = [bad.get("what") for bad in said.get("not_pinned", [])] == [
        f"the tests the entries name did not end within {BOUND} s with every protection in place"]
    # the bound ran out where the run was given up at it: where an idle machine stands
    note_room("seconds", took, f"< {BOUND + MARGIN}", start=BOUND if given_up else 0)
    assert took < BOUND + MARGIN, f"the tool came back after {took:.1f} s for a bound of {BOUND} s"
    assert code == 1
    assert said.get("pinned") == 0
    assert [bad.get("what") for bad in said.get("not_pinned", [])] == [
        f"the tests the entries name did not end within {BOUND} s with every protection in place"]


def test_a_variant_whose_test_leaves_a_descendant_holding_the_output_is_given_up_at_its_bound(holding_bench, monkeypatch):
    check = load_check()
    monkeypatch.setattr(check, "BENCH", holding_bench)
    monkeypatch.setattr(check, "HANGS", BOUND)
    started = time.monotonic()
    result = check.check(check.protections()[0])
    took = time.monotonic() - started
    note_room("seconds", took, f"< {BOUND + MARGIN}", start=BOUND if result["verdict"] == "the tests did not end" else 0)
    assert took < BOUND + MARGIN, f"the tool came back after {took:.1f} s for a bound of {BOUND} s"
    assert result["verdict"] == "the tests did not end"


# --- the workflow --------------------------------------------------------------------------------------------------


def job_block(name: str) -> str:
    text = CI.read_text(encoding="utf-8")
    jobs = text.split("\njobs:\n", 1)[1]
    # a name that stood twice would let one of its two texts go unread: it stands exactly once
    times = len(re.findall(rf"(?m)^  {re.escape(name)}:$", jobs))
    assert times == 1, f"the job {name} stands {times} times in the workflow"
    found = re.search(rf"(?ms)^  {re.escape(name)}:\n(.*?)(?=^  [\w-]+:\n|\Z)", jobs)
    return found.group(1)


def test_the_parts_job_runs_every_part_once_and_each_leg_passes_its_own_part():
    block = job_block("protection-parts")
    legs = legs_in_the_workflow()
    n = len(legs)
    assert n >= 2 and legs == [f"{k}/{n}" for k in range(1, n + 1)]
    # four: with three, the second part was the longest job of a run of the automatic check (1,160 s against the
    # attacks' 1,040 s); with four, no part was the longest job of a run
    assert legs == ["1/4", "2/4", "3/4", "4/4"]
    assert "    runs-on: ubuntu-24.04\n" in block
    assert "    strategy:\n      fail-fast: false\n      matrix:\n        part:\n" in block
    # the job carries no condition, so it cannot be skipped as a whole
    assert not re.search(r"(?m)^\s*if:", block)
    runs = re.findall(r"(?m)^\s+run: (.*check_protections.*)$", block)
    assert runs == ["python -m dodambench.frame run --refuse-all -- python experiments/check_protections.py --part ${{ matrix.part }}"]
    limit = int(re.search(r"(?m)^    timeout-minutes: (\d+)$", block).group(1))
    assert limit % 5 == 0
    # a hang in the run with nothing taken out (its bound is 1,680 s) ends in the tool's own words before the job's
    # limit: half a minute of set-up, the bound, and five minutes more
    assert limit * 60 >= 30 + 1680 + 300
    # the image the container tests need is built in every leg
    assert "run: docker build --quiet -f python/Dockerfile -t dodam-bench/python:dev .\n" in block


def test_the_top_of_the_workflow_is_exactly_this_text():
    """Everything above the jobs, written out: the events it runs on, its token's permissions, which runs cancel
    each other, and the settings every job gets. A change there reaches every job, required or not, so it is a change
    of this test."""
    text = CI.read_text(encoding="utf-8")
    assert text.count("\njobs:\n") == 1
    assert text.split("\njobs:\n", 1)[0] + "\njobs:\n" == (
        "# Runs the benchmark tool's tests on every push to any branch and on every pull request.\n"
        '# Pull requests from forks get a read-only token and no secrets, and this workflow needs neither.\n'
        'name: ci\n'
        '\n'
        'on:\n'
        '  push:\n'
        '  pull_request:\n'
        '\n'
        'permissions:\n'
        '  contents: read\n'
        '\n'
        'concurrency:\n'
        '  group: ci-${{ github.ref }}\n'
        '  cancel-in-progress: true\n'
        '\n'
        '# The check that breaks the pilot\'s files once per test runs in the job "variants", beside the other tests.\n'
        'env:\n'
        '  DODAM_PILOT_VARIANTS: skip\n'
        '\n'
        'jobs:\n'
    )


def test_the_parts_job_is_exactly_this_text():
    """The whole text of the parts job, written out: its legs, its settings and its steps. A leg left out of the
    matrix in any way (an exclusion, a condition on a step), or a step whose failure does not fail its leg, would leave
    that part's entries unchecked while every job is green; any change of this job is a change of this test."""
    assert job_block("protection-parts") == (
        '    runs-on: ubuntu-24.04\n'
        '    timeout-minutes: 35\n'
        '    strategy:\n'
        '      fail-fast: false\n'
        '      matrix:\n'
        '        part:\n'
        '          - 1/4\n'
        '          - 2/4\n'
        '          - 3/4\n'
        '          - 4/4\n'
        '    steps:\n'
        '      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n'
        '        with:\n'
        '          persist-credentials: false\n'
        '      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0\n'
        '        with:\n'
        '          python-version: "3.13"\n'
        "      - name: Install the judge's pinned packages\n"
        '        working-directory: bench\n'
        '        run: |\n'
        '          python -m pip install --require-hashes --only-binary=:all: -r images/judge/requirements.txt\n'
        '      - name: Build the Python language image\n'
        '        working-directory: bench/images\n'
        '        run: docker build --quiet -f python/Dockerfile -t dodam-bench/python:dev .\n'
        '      - name: Break each protection of this part and see a test fail\n'
        '        working-directory: bench\n'
        '        run: python -m dodambench.frame run --refuse-all -- python experiments/check_protections.py --part ${{ matrix.part }}\n'
        '\n'
    ), job_block("protection-parts")


def test_the_job_main_requires_needs_every_part_runs_always_and_passes_only_when_they_passed():
    block = job_block("protections")
    assert block == (
        "    runs-on: ubuntu-24.04\n"
        "    needs: protection-parts\n"
        "    if: always()\n"
        "    timeout-minutes: 5\n"
        "    steps:\n"
        "      - name: Pass only when every part passed\n"
        "        env:\n"
        "          RESULT: ${{ needs.protection-parts.result }}\n"
        "        run: |\n"
        "          echo \"The parts ended: $RESULT\"\n"
        "          test \"$RESULT\" = success\n"
        "\n"), block

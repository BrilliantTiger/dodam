"""The tests of the command-line judge run in two processes inside the job bench, beside the other tests.

These hold how the file is shared out: pytest's option `--share k/N` keeps the tests whose node id, as pytest writes
it, gives the share k by the SHA-256 of its UTF-8 read as one big-endian number, modulo N (the remainder 0 is share
1); together the shares run every test of the file once, each in the order of the whole file; a share that is
malformed is refused before anything is collected; and the step of the job bench starts the three processes, keeps
every line they print and fails when one of them fails.
"""
import re
import subprocess
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[1]
CI = BENCH.parent / ".github" / "workflows" / "ci.yml"
JUDGE = "tests/test_cli_judge.py"


def collect(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *args],
                          cwd=cwd, capture_output=True, text=True, timeout=300)


def node_ids(done: subprocess.CompletedProcess) -> list[str]:
    return [line for line in done.stdout.splitlines() if "::" in line]


EXAMPLE_A = '''import pytest


def test_one():
    pass


def test_two():
    pass


def test_three():
    pass


@pytest.mark.parametrize("case", ["x", "y", "z"])
def test_case(case):
    pass
'''
EXAMPLE_B = '''def test_four():
    pass


def test_five():
    pass
'''

# Each example's share of two, worked out by hand from the rule: the SHA-256 of the UTF-8 of the node id as pytest
# writes it, read as one big-endian number, modulo 2; the remainder 0 is share 1.
SHARES_OF_EXAMPLES = {
    "tests/test_a.py::test_one": 2, "tests/test_a.py::test_two": 2, "tests/test_a.py::test_three": 1,
    "tests/test_a.py::test_case[x]": 1, "tests/test_a.py::test_case[y]": 2, "tests/test_a.py::test_case[z]": 2,
    "tests/test_b.py::test_four": 1, "tests/test_b.py::test_five": 1,
}


@pytest.fixture
def examples(tmp_path):
    """A folder of two test files beside a copy of the bench's own conftest, which holds the option."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "conftest.py").write_bytes((BENCH / "tests" / "conftest.py").read_bytes())
    (tmp_path / "tests" / "test_a.py").write_text(EXAMPLE_A, encoding="utf-8")
    (tmp_path / "tests" / "test_b.py").write_text(EXAMPLE_B, encoding="utf-8")
    return tmp_path


def shares_of(cwd: Path, n: int = 2) -> dict[str, list[int]]:
    seen = {}
    for k in range(1, n + 1):
        done = collect(cwd, "--share", f"{k}/{n}", "tests")
        assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
        for node in node_ids(done):
            seen.setdefault(node, []).append(k)
    return seen


def test_each_example_runs_in_the_share_written_out_for_it(examples):
    assert shares_of(examples) == {node: [k] for node, k in SHARES_OF_EXAMPLES.items()}


def test_a_test_keeps_its_share_when_tests_come_in_beside_it(examples):
    before = shares_of(examples)
    assert sorted(before) == sorted(SHARES_OF_EXAMPLES)
    (examples / "tests" / "test_b.py").write_text(EXAMPLE_B + "\n\ndef test_new():\n    pass\n", encoding="utf-8")
    (examples / "tests" / "test_0.py").write_text("def test_first():\n    pass\n", encoding="utf-8")
    after = shares_of(examples)
    assert {node: after[node] for node in before} == before
    assert after["tests/test_b.py::test_new"] == [2]


def lines_to_run_alone() -> list[str]:
    path = BENCH / "tests" / "run-alone.txt"
    if not path.is_file():
        return []
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]


def listed_to_run_alone() -> list[str]:
    return [line.split("  # ", 1)[0].strip() for line in lines_to_run_alone()]


def test_every_case_listed_to_run_alone_names_its_reason():
    lines = lines_to_run_alone()
    assert lines and all("  # " in line and line.split("  # ", 1)[1].strip() for line in lines), \
        [line for line in lines if "  # " not in line]


def test_the_two_shares_and_the_part_that_runs_alone_run_each_test_of_the_judges_file_once_in_its_order():
    whole = collect(BENCH, JUDGE)
    assert whole.returncode == 0, whole.stderr[-2000:]
    every = node_ids(whole)
    assert len(every) >= 300
    parts = []
    for asked in (("--share", "1/2"), ("--share", "2/2"), ("--alone",)):
        done = collect(BENCH, *asked, JUDGE)
        assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
        part = node_ids(done)
        assert part, f"{' '.join(asked)} holds no test"
        # each part keeps the order the tests have in the whole file
        assert [node for node in every if node in set(part)] == part
        parts.append(part)
    assert sum(len(part) for part in parts) == len(every)
    assert sorted(parts[0] + parts[1] + parts[2]) == sorted(every)
    # the part that runs alone is exactly the cases the list names in this file
    assert parts[2] == [node for node in every if node in set(listed_to_run_alone())]


def test_every_case_listed_to_run_alone_is_a_test_of_the_file_and_stands_once():
    listed = listed_to_run_alone()
    assert listed and len(listed) == len(set(listed))
    every = set(node_ids(collect(BENCH, JUDGE)))
    assert [node for node in listed if node not in every] == []


def test_a_case_the_list_names_leaves_its_share_and_runs_in_the_part_alone(examples):
    (examples / "tests" / "run-alone.txt").write_text("# cases that run alone\ntests/test_a.py::test_two  # a reason\n", encoding="utf-8")
    shares = shares_of(examples)
    assert "tests/test_a.py::test_two" not in shares
    assert shares == {node: [k] for node, k in SHARES_OF_EXAMPLES.items() if node != "tests/test_a.py::test_two"}
    done = collect(examples, "--alone", "tests")
    assert done.returncode == 0 and node_ids(done) == ["tests/test_a.py::test_two"], done.stdout + done.stderr
    # without a share and without --alone every test is collected, the listed one too
    assert sorted(node_ids(collect(examples, "tests"))) == sorted(SHARES_OF_EXAMPLES)


JUDGES_FILE = '''from conftest import note_room


def test_with_a_figure():
    note_room("seconds", 0.5, "< 2")


def test_without_a_figure():
    pass
'''


@pytest.fixture
def judges_file(examples):
    """The examples' folder with a file named as the judge's tests: one test prints a figure, one does not."""
    (examples / "tests" / "test_cli_judge.py").write_text(JUDGES_FILE, encoding="utf-8")
    return examples


def ran(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args], cwd=cwd,
                          capture_output=True, text=True, timeout=300)


def test_a_test_of_the_judges_file_that_prints_no_figure_fails_its_part_unless_it_is_listed_with_a_reason(judges_file, tmp_path):
    said = "a test of the judge's file printed no figure and is listed nowhere with a reason: tests/test_cli_judge.py::test_without_a_figure"
    done = ran(judges_file, "--share", "1/1", f"--basetemp={tmp_path / 'one'}", "tests/test_cli_judge.py")
    assert done.returncode == 1, done.stdout[-2000:] + done.stderr[-2000:]
    assert said in done.stdout + done.stderr, done.stdout[-2000:] + done.stderr[-2000:]
    (judges_file / "tests" / "run-alone.txt").write_text(
        "tests/test_cli_judge.py::test_without_a_figure  # it prints no figure\n", encoding="utf-8")
    for asked in (("--share", "1/1"), ("--alone",)):
        done = ran(judges_file, *asked, f"--basetemp={tmp_path / asked[0].strip('-')}", "tests/test_cli_judge.py")
        assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
        assert said not in done.stdout + done.stderr


NO_FIGURE_OF_ROOM = '''from conftest import note_room


def test_with_a_figure():
    note_room("seconds", 0.5, "< 2")


def test_with_no_figure_of_room():
    note_room("tries", 20, ">= 20", no_figure_because="a count its program caps by design")
'''


def test_a_test_of_the_judges_file_whose_every_line_says_it_is_no_figure_of_room_fails_its_part(examples, tmp_path):
    """A line can say where the test prints it that it is no figure of room: the line is printed with that, and a test
    of the judge's file that prints only such lines has printed no figure, as the check at the end of a part reads."""
    (examples / "tests" / "test_cli_judge.py").write_text(NO_FIGURE_OF_ROOM, encoding="utf-8")
    done = ran(examples, "--share", "1/1", f"--basetemp={tmp_path / 'one'}", "tests/test_cli_judge.py")
    out = done.stdout + done.stderr
    assert done.returncode == 1, out[-2000:]
    assert ("ROOM tests/test_cli_judge.py::test_with_no_figure_of_room | tries | 20.000 | >= 20"
            " | no figure of room: a count its program caps by design") in done.stdout.splitlines(), out[-2000:]
    assert ("a test of the judge's file printed no figure and is listed nowhere with a reason: "
            "tests/test_cli_judge.py::test_with_no_figure_of_room") in out, out[-2000:]
    assert "listed nowhere with a reason: tests/test_cli_judge.py::test_with_a_figure" not in out, out[-2000:]


STARTS = '''from conftest import note_room


def test_starts():
    note_room("seconds", 2.5, "< 20", start=2.0)
    note_room("seconds", 1.5, "< 20", start=2.0)
    note_room("seconds", 0.9, "< 2", start=0.6, read_from_text=True)
    note_room("seconds", 0.5, "< 2", start=0.6, read_from_text=True)
    note_room("seconds", 0.5, "< 2")
'''


def test_a_line_names_its_starting_point_only_at_or_below_the_time_measured(examples, tmp_path):
    """A test hands the line where an idle machine stands, and whether that is read from the program's text; the line
    names it only where it is not above the time measured, so that no figure is counted from above itself."""
    (examples / "tests" / "test_starts.py").write_text(STARTS, encoding="utf-8")
    done = ran(examples, f"--basetemp={tmp_path / 'one'}", "tests/test_starts.py")
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    assert [line for line in done.stdout.splitlines() if line.startswith("ROOM ")] == [
        "ROOM tests/test_starts.py::test_starts | seconds | 2.500 | < 20 (from 2)",
        "ROOM tests/test_starts.py::test_starts | seconds | 1.500 | < 20",
        "ROOM tests/test_starts.py::test_starts | seconds | 0.900 | < 2 (from 0.6, read from the program's text)",
        "ROOM tests/test_starts.py::test_starts | seconds | 0.500 | < 2",
        "ROOM tests/test_starts.py::test_starts | seconds | 0.500 | < 2"], done.stdout[-2000:]

def test_a_case_listed_to_run_alone_without_its_reason_is_refused(judges_file):
    (judges_file / "tests" / "run-alone.txt").write_text("tests/test_cli_judge.py::test_without_a_figure\n", encoding="utf-8")
    done = collect(judges_file, "--alone", "tests")
    assert done.returncode == 4, done.stdout[-2000:] + done.stderr[-2000:]
    assert "every case listed to run alone names its reason after '  # ': 'tests/test_cli_judge.py::test_without_a_figure'" in done.stderr, done.stderr[-2000:]


def test_the_part_alone_is_never_asked_together_with_a_share(examples):
    done = collect(examples, "--alone", "--share", "1/2", "tests")
    assert done.returncode == 4, done.stdout[-2000:] + done.stderr[-2000:]
    assert "--alone and --share are two different parts: give one of them" in done.stderr, done.stderr[-2000:]


REFUSED = [
    ("0/2", "--share takes k/N, two whole numbers from 1 without leading zeros, such as 1/2, not '0/2'"),
    ("1/0", "--share takes k/N, two whole numbers from 1 without leading zeros, such as 1/2, not '1/0'"),
    ("01/2", "--share takes k/N, two whole numbers from 1 without leading zeros, such as 1/2, not '01/2'"),
    ("abc", "--share takes k/N, two whole numbers from 1 without leading zeros, such as 1/2, not 'abc'"),
    ("1/2 ", "--share takes k/N, two whole numbers from 1 without leading zeros, such as 1/2, not '1/2 '"),
    ("１/2", "--share takes k/N, two whole numbers from 1 without leading zeros, such as 1/2, not '１/2'"),
    ("3/2", "--share k/N has no share above N, and k is above N in '3/2'"),
]


@pytest.mark.parametrize("share, said", REFUSED, ids=[share for share, _ in REFUSED])
def test_a_malformed_share_is_refused_before_anything_is_collected(examples, share, said):
    done = collect(examples, "--share", share, "tests")
    assert done.returncode == 4, done.stdout[-2000:] + done.stderr[-2000:]
    assert said in done.stderr, done.stderr[-2000:]
    assert node_ids(done) == []


def test_a_share_that_holds_no_test_ends_as_a_run_that_collected_nothing(examples):
    # tests/test_a.py::test_three is in share 1 of 2, so share 2 of 2 of it holds nothing
    done = collect(examples, "--share", "2/2", "tests/test_a.py::test_three")
    assert done.returncode == 5, done.stdout[-2000:] + done.stderr[-2000:]
    assert node_ids(done) == []
    done = collect(examples, "--share", "1/2", "tests/test_a.py::test_three")
    assert done.returncode == 0 and node_ids(done) == ["tests/test_a.py::test_three"]


def test_without_a_share_every_test_is_collected(examples):
    done = collect(examples, "tests")
    assert done.returncode == 0
    assert sorted(node_ids(done)) == sorted(SHARES_OF_EXAMPLES)


# --- the step of the job bench ---------------------------------------------------------------------------------------


def test_the_step_that_runs_the_tests_is_exactly_this_text():
    """Three processes, started together: the two shares of the judge's file and every other test of the bench but
    the desk's two files and the Gemini job's tests. Each prints one line for each test, unbuffered, under a mark of
    its own, so that the lines of all three stand in the job's log also when the job is cut off; each uses a temporary
    base of its own outside the repository; and the step fails when any of the three failed."""
    text = CI.read_text(encoding="utf-8")
    bench = text.split("\n  bench:\n", 1)[1].split("\n  variants:\n", 1)[0]
    step = bench[bench.index("      - name: Run the tests\n"):]
    # the step ends at the blank line after it; what follows is the comment above the next job
    step = step[:step.index("\n\n") + 2]
    assert step == (
        "      - name: Run the tests\n"
        "        working-directory: bench\n"
        "        env:\n"
        "          PYTHONUNBUFFERED: \"1\"\n"
        "        run: |\n"
        "          base=$(mktemp -d)\n"
        "          ( set -o pipefail; python -m pytest -q -p no:cacheprovider -vv --share 1/2 --basetemp=\"$base/judge-1\" tests/test_cli_judge.py 2>&1 | sed -u \"s/^/judge 1| /\" ) &\n"
        "          first=$!\n"
        "          ( set -o pipefail; python -m pytest -q -p no:cacheprovider -vv --share 2/2 --basetemp=\"$base/judge-2\" tests/test_cli_judge.py 2>&1 | sed -u \"s/^/judge 2| /\" ) &\n"
        "          second=$!\n"
        "          set +e\n"
        "          ( set -o pipefail; python -m pytest -q -p no:cacheprovider --basetemp=\"$base/rest\" --ignore=tests/test_gemini.py --ignore=tests/test_desk.py --ignore=tests/test_desk_lock.py --ignore=tests/test_cli_judge.py 2>&1 | sed -u \"s/^/rest| /\" )\n"
        "          rest=$?\n"
        "          wait \"$first\"\n"
        "          judged_1=$?\n"
        "          wait \"$second\"\n"
        "          judged_2=$?\n"
        "          echo \"The three processes ended: rest $rest, judge 1 $judged_1, judge 2 $judged_2\"\n"
        "          ( set -o pipefail; python -m pytest -q -p no:cacheprovider -vv --alone --basetemp=\"$base/alone\" tests/test_cli_judge.py 2>&1 | sed -u \"s/^/alone| /\" )\n"
        "          alone=$?\n"
        "          echo \"The part alone ended: $alone\"\n"
        "          [ \"$rest\" -eq 0 ] && [ \"$judged_1\" -eq 0 ] && [ \"$judged_2\" -eq 0 ] && [ \"$alone\" -eq 0 ]\n"
        "\n"
    ), step


def test_the_comment_above_the_step_says_three_processes():
    text = CI.read_text(encoding="utf-8")
    bench = text.split("\n  bench:\n", 1)[1].split("\n  variants:\n", 1)[0]
    comment = bench[:bench.index("      - name: Run the tests\n")].rsplit("      - name: Apply Dodam's patch to Harbor\n", 1)[1]
    assert "the tests of the command-line judge run in two processes beside the others" in comment, comment
    assert "the step fails where any of the three fails" in comment, comment

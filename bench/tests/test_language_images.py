"""The automatic check builds every language image and runs the judge's tests in each.

The judge refuses some calls of the program it judges, and what follows differs with the language's runtime. These
hold the job that builds the seven images by the workflow's own text: the images it builds, by name and in order,
the name each image gets, the tests it runs in each, what it does when an image does not build or a test fails or is
skipped (it says which image, builds the next all the same and fails at the end), and its limit. The step's own
shell is run here with stand-ins for Docker and for the test runner, so what is held is what the step does, not
only what it says.
"""
import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from dodambench.languages import LANGUAGES

BENCH = Path(__file__).resolve().parents[1]
CI = BENCH.parent / ".github" / "workflows" / "ci.yml"
STEP = "Build each language's image and run the judge's tests in it"

# written out here, not read from the languages' table: the images in the order the job builds them
SEVEN = ["python", "typescript", "java", "csharp", "go", "rust", "cpp"]
IMAGES = {"python": "dodam-bench/python:dev", "typescript": "dodam-bench/typescript:dev",
          "java": "dodam-bench/java:dev", "csharp": "dodam-bench/csharp:dev", "go": "dodam-bench/go:dev",
          "rust": "dodam-bench/rust:dev", "cpp": "dodam-bench/cpp:dev"}
EACH = "tests/test_cli_runtimes.py::test_each_runtime_copies_sends_relays_and_serves_a_file_whole_under_the_judges_filter"
HELPERS = "tests/test_cli_runtimes.py::test_no_helper_may_be_named_like_a_module_of_the_judges_python"
SERVED_JAVA = "tests/test_cli_runtimes.py::test_a_served_java_program_makes_its_temporary_files_where_a_python_one_does"
TESTS = {lang: [f"{EACH}[{lang}]", f"{HELPERS}[{lang}]"] + ([SERVED_JAVA] if lang == "java" else []) for lang in SEVEN}
# the step's own lines (in the workflow, under the step named in STEP)
BUILT_NOT = "::error::The {lang} image did not build."
FAILED = "::error::The judge's tests failed in the {lang} image."
SKIPPED = "::error::A test was skipped in the {lang} image, in the job that is there to run it."
ALL_PASSED = "All seven images were built, and the judge's tests passed in each."


def job_block(name: str) -> str:
    jobs = CI.read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
    found = re.search(rf"(?ms)^  {re.escape(name)}:\n(.*?)(?=^  [\w-]+:\n|\Z)", jobs)
    assert found, f"the workflow has no job {name}"
    return found.group(1)


def step_script() -> str:
    block = job_block("language-images")
    found = re.search(rf"(?ms)^      - name: {re.escape(STEP)}\n        working-directory: bench\n        run: \|\n"
                      r"(.*?)(?=^      - |\Z)", block)
    assert found, f"the job has no step '{STEP}' that runs in bench"
    return textwrap.dedent(found.group(1))


FAKE_DOCKER = r'''#!/bin/sh
echo "docker $*" >> "$FAKE_CALLS"
if [ "$1" = build ]; then
  for no in $FAKE_NO_BUILD; do
    case "$*" in *"images/$no/Dockerfile"*) echo "E: Version '1.0' for 'probe-$no' was not found"; exit 100;; esac
  done
  echo "built"
  exit 0
fi
if [ "$1" = image ]; then
  echo 1000
  exit 0
fi
exit 9
'''
FAKE_PYTHON = r'''#!/bin/sh
echo "python $*" >> "$FAKE_CALLS"
for a in "$@"; do
  case "$a" in
    *"[$FAKE_FAILS]") echo "probe output of a failing run in $FAKE_FAILS"; echo "1 failed, 1 passed in 1.00s"; exit 1;;
    *"[$FAKE_SKIPS]") echo "probe output of a skipping run in $FAKE_SKIPS"; echo "1 passed, 1 skipped in 1.00s"; exit 0;;
  esac
done
echo "probe output of a passing run"
echo "2 passed in 1.00s"
exit 0
'''


def run_step(tmp_path: Path, no_build: str = "", fails: str = "none", skips: str = "none"):
    """Runs the step's shell as GitHub runs it, with stand-ins for docker and python first on the path."""
    tools, work = tmp_path / "tools", tmp_path / "bench"
    tools.mkdir()
    work.mkdir()
    for name, text in (("docker", FAKE_DOCKER), ("python", FAKE_PYTHON)):
        (tools / name).write_text(text, encoding="utf-8")
        (tools / name).chmod(0o755)
    calls = tmp_path / "calls.txt"
    calls.write_text("", encoding="utf-8")
    script = tmp_path / "step.sh"
    script.write_text(step_script(), encoding="utf-8")
    env = {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "FAKE_CALLS": str(calls),
           "FAKE_NO_BUILD": no_build, "FAKE_FAILS": fails, "FAKE_SKIPS": skips}
    done = subprocess.run([shutil.which("bash"), "--noprofile", "--norc", "-eo", "pipefail", str(script)], cwd=work,
                          env=env, capture_output=True, text=True, timeout=60)
    return done, calls.read_text(encoding="utf-8").splitlines()


def errors(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.startswith("::error::")]


def test_the_job_builds_the_seven_images_by_name_in_this_order():
    loop = re.findall(r"(?m)^ *for lang in (.*); do$", step_script())
    assert loop == [" ".join(SEVEN)]
    assert sorted(LANGUAGES) == sorted(SEVEN), "a language without its image in the job, or an image of no language"
    for lang in SEVEN:
        assert (BENCH / "images" / lang / "Dockerfile").is_file(), lang


def test_each_image_is_built_from_its_own_folder_under_the_name_the_judge_looks_for(tmp_path):
    assert {lang: LANGUAGES[lang].image for lang in SEVEN} == IMAGES
    done, calls = run_step(tmp_path)
    builds = [call for call in calls if call.startswith("docker build ")]
    assert builds == [f"docker build --progress=plain -f images/{lang}/Dockerfile -t {IMAGES[lang]} images"
                      for lang in SEVEN], done.stdout + done.stderr


def test_each_image_runs_the_tests_written_here_and_nothing_else(tmp_path):
    done, calls = run_step(tmp_path)
    runs = [call for call in calls if call.startswith("python ")]
    assert runs == [f"python -m pytest -q -p no:cacheprovider -rs --durations=0 {' '.join(TESTS[lang])}"
                    for lang in SEVEN], done.stdout + done.stderr


def test_every_test_named_for_an_image_is_a_test_of_the_runtimes_file(tmp_path):
    named = [test for lang in SEVEN for test in TESTS[lang]]
    assert len(named) == len(set(named)) == 15
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--collect-only",
                           f"--basetemp={tmp_path / 'collect'}", *named], cwd=BENCH, capture_output=True, text=True,
                          timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    assert [line for line in done.stdout.splitlines() if line.startswith("tests/")] == named


def test_when_every_image_builds_and_every_test_passes_the_step_passes_and_says_so(tmp_path):
    done, _ = run_step(tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert errors(done.stdout) == []
    assert done.stdout.splitlines()[-1] == ALL_PASSED
    for lang in SEVEN:
        assert f"::group::The {lang} image" in done.stdout.splitlines()


@pytest.mark.parametrize("lang", SEVEN)
def test_an_image_that_does_not_build_fails_the_step_by_its_name_and_the_others_are_still_built_and_tested(tmp_path, lang):
    done, calls = run_step(tmp_path, no_build=lang)
    assert done.returncode == 1, done.stdout + done.stderr
    assert errors(done.stdout) == [BUILT_NOT.format(lang=lang)]
    # the build's whole output is printed, and every other image is built and tested
    assert f"E: Version '1.0' for 'probe-{lang}' was not found" in done.stdout.splitlines()
    assert len([call for call in calls if call.startswith("docker build ")]) == 7
    tested = [lang_ for lang_ in SEVEN if any(call.endswith(f"[{lang_}]") or f"[{lang_}] " in call
                                              for call in calls if call.startswith("python "))]
    assert tested == [other for other in SEVEN if other != lang]
    assert ALL_PASSED not in done.stdout


def test_a_failing_test_a_skipped_test_and_an_image_that_does_not_build_are_each_named_and_none_stops_the_others(tmp_path):
    done, calls = run_step(tmp_path, no_build="cpp", fails="go", skips="rust")
    assert done.returncode == 1, done.stdout + done.stderr
    assert errors(done.stdout) == [FAILED.format(lang="go"), SKIPPED.format(lang="rust"), BUILT_NOT.format(lang="cpp")]
    lines = done.stdout.splitlines()
    # what the test runner said is printed whole, in the failing image and in the one that skipped
    assert "probe output of a failing run in go" in lines and "1 failed, 1 passed in 1.00s" in lines
    assert "probe output of a skipping run in rust" in lines and "1 passed, 1 skipped in 1.00s" in lines
    assert len([call for call in calls if call.startswith("docker build ")]) == 7
    assert len([call for call in calls if call.startswith("python ")]) == 6
    assert ALL_PASSED not in done.stdout


def test_the_job_is_exactly_this_text():
    """The whole text of the job, written out: its limit, its comment and its steps. An image left out of the loop,
    a test left out of an image, a step whose failure does not fail the job, or a condition that lets it be skipped
    would leave a language unchecked while every job is green; any change of this job is a change of this test."""
    assert job_block("language-images") == WHOLE


WHOLE = (
    '    runs-on: ubuntu-24.04\n'
    '    timeout-minutes: 30\n'
    "    # Every language image is built, one after the other, and the judge's tests that need that image run in it. The\n"
    '    # judge refuses some calls of the program it judges, and what a runtime does then differs between the languages,\n'
    '    # so a change of the judge or of an image shows here in each of the seven. In each image a program of the\n'
    '    # language copies a file, sends one over a local socket, copies one connection into another and serves one\n'
    "    # through the web framework of the language's prepared web solutions, and the library calls that are pinned as\n"
    "    # failing still fail; a helper of a task is named like no module of that image's Python for the judge; and in\n"
    '    # the Java image a served program makes its temporary files where a Python one does, beside the Python image\n'
    '    # built before it. An image that does not build, a test that fails and a test that is skipped are each written\n'
    "    # down with the image's name, the next image is built all the same, and the job fails at the end naming every\n"
    "    # image that failed. A build's whole output is printed when it fails.\n"
    "    # The line for job times: over the job's first attempts the median takes at most 0.42 of the time limit and the\n"
    '    # largest at most 0.58. Beyond that the limit holds room for one test that does not end: a judging in an image is\n'
    '    # given up after at most 20 minutes, and the test fails in its own words. So the limit is the smallest multiple of\n'
    '    # 5 minutes at least the median over 0.42, the largest over 0.58, and the largest and 20. Over six first attempts\n'
    '    # on side runs of 30 November 2026 (342 to 461 s): max(6.29 / 0.42 = 14.98, 7.68 / 0.58 = 13.25, 7.68 + 20 =\n'
    '    # 27.68) = 27.68, so 30.\n'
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
    "      - name: Build each language's image and run the judge's tests in it\n"
    '        working-directory: bench\n'
    '        run: |\n'
    '          failed=()\n'
    '          for lang in python typescript java csharp go rust cpp; do\n'
    '            echo "::group::The $lang image"\n'
    '            echo "Disk left before the build: $(df -B1M --output=avail / | tail -1 | tr -d \' \') MB"\n'
    '            start=$SECONDS\n'
    '            if docker build --progress=plain -f "images/$lang/Dockerfile" -t "dodam-bench/$lang:dev" images > "build-$lang.log" 2>&1; then\n'
    '              echo "Built in $((SECONDS - start)) s, $(docker image inspect --format \'{{.Size}}\' "dodam-bench/$lang:dev") bytes"\n'
    '              tests=("tests/test_cli_runtimes.py::test_each_runtime_copies_sends_relays_and_serves_a_file_whole_under_the_judges_filter[$lang]"\n'
    '                     "tests/test_cli_runtimes.py::test_no_helper_may_be_named_like_a_module_of_the_judges_python[$lang]")\n'
    '              if [ "$lang" = java ]; then\n'
    '                tests+=("tests/test_cli_runtimes.py::test_a_served_java_program_makes_its_temporary_files_where_a_python_one_does")\n'
    '              fi\n'
    '              start=$SECONDS\n'
    '              set +e\n'
    '              python -m pytest -q -p no:cacheprovider -rs --durations=0 "${tests[@]}" > "tests-$lang.log" 2>&1\n'
    '              code=$?\n'
    '              set -e\n'
    '              cat "tests-$lang.log"\n'
    '              echo "Tested in $((SECONDS - start)) s"\n'
    '              if [ "$code" -ne 0 ]; then\n'
    '                failed+=("The judge\'s tests failed in the $lang image.")\n'
    '              elif grep -q "skipped" "tests-$lang.log"; then\n'
    '                failed+=("A test was skipped in the $lang image, in the job that is there to run it.")\n'
    '              fi\n'
    '            else\n'
    '              cat "build-$lang.log"\n'
    '              failed+=("The $lang image did not build.")\n'
    '            fi\n'
    '            echo "Disk left after the $lang image: $(df -B1M --output=avail / | tail -1 | tr -d \' \') MB"\n'
    '            echo "::endgroup::"\n'
    '          done\n'
    '          if [ "${#failed[@]}" -ne 0 ]; then\n'
    '            for line in "${failed[@]}"; do\n'
    '              echo "::error::$line"\n'
    '            done\n'
    '            exit 1\n'
    '          fi\n'
    '          echo "All seven images were built, and the judge\'s tests passed in each."\n'
)

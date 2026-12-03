"""Private tasks: tasks kept in a second place, outside the public repository.

Every private place here is a stand-in that the test makes in its own temporary folder; nothing private is
read, copied or fetched. A stand-in public checkout is a folder with a `.git` and a `bench/dodambench` in it.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import edit, unseparated, write
from dodambench.convert import ConversionError, to_harbor
from dodambench.task import diagnostics, load_task
from dodambench.vet import VetError, vet

BENCH = Path(__file__).resolve().parents[1]
MARKER = "dodam-private-tasks.toml"

# The messages of the tools, copied from the lines that print them.
ON_PUBLIC = "a private task must not stand in the public repository"
MUST_SAY = 'a task of the private repository must say visibility = "private"'
IN_NEITHER = "a private task must stand in a checkout of the private repository"
BAD_FIELD = "visibility must be one of ['private', 'public']"
OUTPUT = "of a private task is written only inside the private checkout that holds the task"


def git(folder: Path, *args: str) -> str:
    env = {"GIT_AUTHOR_NAME": "stand-in", "GIT_AUTHOR_EMAIL": "stand-in@example.invalid",
           "GIT_COMMITTER_NAME": "stand-in", "GIT_COMMITTER_EMAIL": "stand-in@example.invalid",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "PATH": "/usr/bin:/bin"}
    return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, text=True,
                          env=env).stdout


def public_checkout(tmp_path: Path) -> Path:
    """A stand-in public checkout: a git checkout that holds the tools' package folder."""
    root = tmp_path / "public"
    if not root.exists():
        (root / "bench" / "dodambench").mkdir(parents=True)
        (root / "bench" / "dodambench" / "__init__.py").write_text("", encoding="utf-8")
        git(root, "init", "-q")
    return root


def private_checkout(tmp_path: Path, name: str = "hidden") -> Path:
    """A stand-in private checkout: the marker file at its root and its tasks in tasks/."""
    root = tmp_path / name
    (root / "tasks").mkdir(parents=True, exist_ok=True)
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


def listing(root: Path) -> list[str]:
    """Every file and folder under root, links not followed."""
    found = []
    for folder, dirs, files in os.walk(root):
        rel = Path(folder).relative_to(root)
        found += [(rel / name).as_posix() for name in dirs + files]
    return sorted(found)


def matches(got: list[str], expected: list[str]) -> bool:
    """Each expected message stands in one message the tool gave, and the tool gave no other."""
    rest = list(got)
    for text in expected:
        hit = next((g for g in rest if text in g), None)
        if hit is None:
            return False
        rest.remove(hit)
    return rest == []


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
        "severity": "error", "file": "task.toml", "key": "visibility", "message": ON_PUBLIC}]


def test_a_public_task_in_the_private_checkout_is_a_problem(cli_task_dir, tmp_path):
    place = private_checkout(tmp_path) / "tasks" / "cli-demo"
    shutil.move(str(cli_task_dir), str(place))
    assert diagnostics(load_task(place)) == [{
        "severity": "error", "file": "task.toml", "key": "visibility", "message": MUST_SAY}]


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


def test_a_private_place_without_a_tasks_folder_is_refused(tmp_path):
    folder = tmp_path / "hidden"
    folder.mkdir()
    (folder / MARKER).write_text("schema = 1\n", encoding="utf-8")
    done = subprocess.run([sys.executable, "-m", "dodambench.task", "--all", "--private", str(folder)],
                          capture_output=True, text=True, cwd=BENCH)
    assert done.returncode == 2 and "Traceback" not in done.stderr
    assert json.loads(done.stdout).get("problems") == [{
        "severity": "error", "file": "tasks", "key": "", "message": "the private place has no tasks folder"}]


def test_a_private_place_whose_tasks_folder_holds_no_task_says_none_was_checked(tmp_path):
    hidden = private_checkout(tmp_path)
    code, report, _ = check_all("--private", str(hidden))
    assert code == 0 and report["private"] == []
    done = subprocess.run([sys.executable, "-m", "dodambench.task", "--all", "--private", str(hidden), "--text"],
                          capture_output=True, text=True, cwd=BENCH)
    assert "private tasks: 0 checked, 0 with problems" in done.stdout


def test_the_format_check_asks_the_places_whether_the_private_place_is_a_private_checkout(tmp_path, monkeypatch,
                                                                                         capsys):
    """The answer is replaced while the marker stays where it is: the format check follows the answer."""
    from dodambench import places as place_answers, task as format_check
    hidden = private_checkout(tmp_path)
    asked = []

    def answer(folder):
        asked.append(Path(folder))
        return False
    monkeypatch.setattr(place_answers, "is_private_root", answer, raising=False)
    capsys.readouterr()
    code = format_check.main(["--all", "--private", str(hidden)])
    assert (hidden / MARKER).is_file()
    assert code == 2 and asked[:1] == [hidden]
    assert json.loads(capsys.readouterr().out).get("problems") == [{
        "severity": "error", "file": MARKER, "key": "",
        "message": f"the private place has no {MARKER} at its root"}]


# --- the two marks, by the place a task stands in, in every tool -----------------------------------------------
# The field of task.toml by the place the task stands in, for each tool. Every tool that makes something is
# given an output folder inside the stand-in public checkout; a refused call leaves that checkout as it was.

FIELDS = {"private": 'visibility = "private"', "public": 'visibility = "public"', "missing": "",
          "another word": 'visibility = "secret"'}
WRITTEN = "written"

# (field, place): (what the format check says, what each tool that writes does with an output in public)
TABLE = {
    ("private", "under a marker"): ([], [OUTPUT]),
    ("private", "in a public checkout"): ([ON_PUBLIC], [ON_PUBLIC]),
    ("private", "in neither"): ([IN_NEITHER], [IN_NEITHER]),
    ("private", "in a public checkout through a link"): ([ON_PUBLIC], [ON_PUBLIC]),
    ("public", "under a marker"): ([MUST_SAY], [MUST_SAY]),
    ("public", "in a public checkout"): ([], WRITTEN),
    ("public", "in neither"): ([], WRITTEN),
    ("public", "in a public checkout through a link"): ([ON_PUBLIC], [ON_PUBLIC]),
    ("missing", "under a marker"): ([BAD_FIELD, MUST_SAY], [BAD_FIELD, MUST_SAY]),
    ("missing", "in a public checkout"): ([BAD_FIELD], [BAD_FIELD]),
    ("missing", "in neither"): ([BAD_FIELD], [BAD_FIELD]),
    ("missing", "in a public checkout through a link"): ([BAD_FIELD, ON_PUBLIC], [BAD_FIELD, ON_PUBLIC]),
    ("another word", "under a marker"): ([BAD_FIELD, MUST_SAY], [BAD_FIELD, MUST_SAY]),
    ("another word", "in a public checkout"): ([BAD_FIELD], [BAD_FIELD]),
    ("another word", "in neither"): ([BAD_FIELD], [BAD_FIELD]),
    ("another word", "in a public checkout through a link"): ([BAD_FIELD, ON_PUBLIC], [BAD_FIELD, ON_PUBLIC]),
}


def placed(source: Path, task_id: str, field: str, place: str, tmp_path: Path) -> tuple[Path, Path]:
    """The task put in its place with its field; and the stand-in public checkout, which is always made."""
    public = public_checkout(tmp_path)
    if place == "under a marker":
        dest = private_checkout(tmp_path) / "tasks" / task_id
    elif place == "in a public checkout":
        dest = public / "bench" / "tasks" / task_id
    elif place == "in neither":
        dest = tmp_path / "elsewhere" / task_id
    else:
        dest = private_checkout(tmp_path) / "tasks" / task_id
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(dest))
    edit(dest / "task.toml", 'visibility = "public"', FIELDS[field])
    if place == "in a public checkout through a link":
        link = public / "bench" / "tasks" / task_id
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(dest, target_is_directory=True)
        return link, public
    return dest, public


def web_stand_in(tmp_path: Path) -> Path:
    """The public web sample, copied and renamed: a stand-in, not a private task."""
    task = tmp_path / "source" / "web-stand-in"
    shutil.copytree(BENCH / "tasks" / "web-signup", task)
    edit(task / "task.toml", 'id = "web-signup"', 'id = "web-stand-in"')
    return task


@pytest.mark.parametrize("field, place", sorted(TABLE))
def test_the_format_check_by_field_and_place(cli_task_dir, tmp_path, field, place):
    task, _ = placed(cli_task_dir, "cli-demo", field, place, tmp_path)
    said = [p["message"] for p in diagnostics(load_task(task))]
    assert sorted(said) == sorted(TABLE[field, place][0]), said


def stand_in_container(monkeypatch) -> list[tuple[dict, dict]]:
    """The vetting in an image with a stand-in in the container's place: it keeps the files the judge would be
    given (the tests and the solution) and fails as a container that cannot start."""
    from dodambench import vet as vetting
    given = []

    def judged_in_image(image, tests_dir, solution_dir, *args, **kwargs):
        given.append((files_of(tests_dir), files_of(solution_dir)))
        raise vetting.JudgeFault("a stand-in container")
    monkeypatch.setattr(vetting, "judge_in_image", judged_in_image)
    monkeypatch.setattr(vetting, "machine_memory_mb", lambda: 8192)
    return given


IMAGE = "dodam-bench/python:dev"


def run_tool(tool: str, task: Path, out: Path, tmp_path: Path, image: str | None = None) -> list[str] | str:
    """The messages of a refusal, or WRITTEN when the tool made its output."""
    from test_pilot import FakeRunner, pilot, pilot_args
    try:
        if tool == "converter":
            to_harbor(load_task(task), "python", out)
        elif tool == "vetting":
            vet(load_task(task), "python", out, **({"image": image} if image else unseparated(vet)))
        else:
            pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, task_path=task, out_root=out))
    except ConversionError as err:
        return str(err).split("; ")
    except VetError as err:
        return [p["message"] for p in err.problems]
    except pilot.PilotError as err:
        return str(err).split("; ")
    return WRITTEN


@pytest.mark.parametrize("tool", ["converter", "vetting", "pilot"])
@pytest.mark.parametrize("field, place", sorted(TABLE))
def test_every_tool_by_field_and_place(cli_task_dir, tmp_path, field, place, tool):
    source = web_stand_in(tmp_path) if tool == "pilot" else cli_task_dir
    task, public = placed(source, source.name, field, place, tmp_path)
    out = public / "bench" / "out" / tool
    before = listing(public)
    outcome = run_tool(tool, task, out, tmp_path)
    expected = TABLE[field, place][1]
    if expected == WRITTEN:
        assert outcome == WRITTEN and out.is_dir()
    else:
        assert outcome != WRITTEN and matches(outcome, expected), outcome
        assert listing(public) == before


# Where a private task's outputs may go: inside the private checkout that holds it, its work folders too; nowhere
# else.
OUTPUTS = {"its own private checkout": WRITTEN, "neither place": [OUTPUT], "another private checkout": [OUTPUT]}


@pytest.mark.parametrize("tool", ["converter", "vetting", "pilot"])
@pytest.mark.parametrize("where", sorted(OUTPUTS))
def test_a_private_task_s_output_goes_only_to_its_own_private_checkout(cli_task_dir, tmp_path, monkeypatch, where,
                                                                      tool):
    source = web_stand_in(tmp_path) if tool == "pilot" else cli_task_dir
    task, public = placed(source, source.name, "private", "under a marker", tmp_path)
    out = {"its own private checkout": task.parents[1] / "out" / tool,
           "neither place": tmp_path / "elsewhere-out" / tool,
           "another private checkout": private_checkout(tmp_path, "other-hidden") / "out" / tool}[where]
    image = None
    if tool == "vetting":  # a private task is judged in its image only
        stand_in_container(monkeypatch)
        image = IMAGE
    outcome = run_tool(tool, task, out, tmp_path, image)
    if OUTPUTS[where] == WRITTEN:
        assert outcome == WRITTEN and out.is_dir()
    else:
        assert outcome != WRITTEN and matches(outcome, OUTPUTS[where]), outcome
        assert not out.exists()


def work_folders_of_the_vetting(task: Path, tmp_path: Path, monkeypatch, image: bool) -> list[Path]:
    """The work folders the vetting made for one task: where it put the harness's task (in an image) or the
    solutions it built (without one). Each is gone when the vetting ends."""
    from dodambench import vet as vetting
    used = []
    real_harbor, real_materialize = vetting.to_harbor, vetting.materialize

    def to_harbor_seen(task, lang, out_root, *args, **kwargs):
        used.append(Path(out_root))
        return real_harbor(task, lang, out_root, *args, **kwargs)

    def materialize_seen(task, variant, dest, *args, **kwargs):
        used.append(Path(dest).parents[2])
        return real_materialize(task, variant, dest, *args, **kwargs)
    monkeypatch.setattr(vetting, "to_harbor", to_harbor_seen)
    monkeypatch.setattr(vetting, "materialize", materialize_seen)
    monkeypatch.setattr(vetting, "machine_memory_mb", lambda: 8192)

    def judged_in_image(*args, **kwargs):
        raise vetting.JudgeFault("a stand-in container")
    monkeypatch.setattr(vetting, "judge_in_image", judged_in_image)
    out = (task.parents[1] / "out" / "vet") if task.parents[1].joinpath(MARKER).is_file() else tmp_path / "vet-out"
    if image:
        results = vet(load_task(task), "python", out, image="dodam-bench/python:dev")
    else:
        results = vet(load_task(task), "python", out, **unseparated(vet))
    assert results and used
    assert [folder for folder in used if folder.exists()] == []
    return [folder.resolve() for folder in used]


def test_the_vetting_s_work_folder_of_a_private_task_stands_in_its_private_checkout(cli_task_dir, tmp_path,
                                                                                     monkeypatch):
    task, _ = placed(cli_task_dir, "cli-demo", "private", "under a marker", tmp_path)
    own = (task.parents[1] / "out").resolve()
    used = work_folders_of_the_vetting(task, tmp_path, monkeypatch, image=True)
    assert [folder for folder in used if own not in folder.parents] == []


@pytest.mark.parametrize("image", [True, False], ids=["in an image", "without an image"])
def test_the_vetting_s_work_folder_of_a_public_task_stands_in_the_system_s_temporary_folder(cli_task_dir, tmp_path,
                                                                                            monkeypatch, image):
    import tempfile
    task, _ = placed(cli_task_dir, "cli-demo", "public", "in neither", tmp_path)
    system = Path(tempfile.gettempdir()).resolve()
    used = work_folders_of_the_vetting(task, tmp_path, monkeypatch, image)
    assert [folder for folder in used if system not in folder.parents] == []


def test_the_harness_s_folders_of_a_private_task_stand_in_its_private_checkout(tmp_path):
    from test_pilot import FakeRunner, pilot, pilot_args
    task, _ = placed(web_stand_in(tmp_path), "web-stand-in", "private", "under a marker", tmp_path)
    own = task.parents[1].resolve()
    out = task.parents[1] / "out" / "pilot"
    runner = FakeRunner()
    pilot.run_pilot(runner=runner, **pilot_args(tmp_path, task_path=task, out_root=out))
    record = json.loads((out / "20261117T070000Z" / "python" / "record.json").read_text())
    assert own in Path(record["harbor_job"]).resolve().parents
    harnessed = [cmd for cmd, _ in runner.calls if "-p" in cmd and "-o" in cmd]
    paths = [Path(cmd[cmd.index(flag) + 1]) for cmd in harnessed for flag in ("-p", "-o")]
    assert paths and [p for p in paths if own not in p.resolve().parents] == []


# --- the converter ---------------------------------------------------------------------------------------------


def files_of(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_the_converter_writes_the_same_task_for_a_private_task_but_its_visibility(cli_task_dir, tmp_path):
    public, private = same_task_twice(cli_task_dir, tmp_path)
    one = files_of(to_harbor(load_task(public), "python", tmp_path / "out-public"))
    two = files_of(to_harbor(load_task(private), "python", private.parents[1] / "out" / "harbor"))
    assert sorted(one) == sorted(two)
    differ = sorted(name for name in one if one[name] != two[name])
    assert differ == ["task.toml"]
    lines = [(a, b) for a, b in zip(one["task.toml"].decode().splitlines(), two["task.toml"].decode().splitlines())
             if a != b]
    assert lines == [('visibility = "public"', 'visibility = "private"')]


def test_a_link_into_a_public_checkout_is_followed(cli_task_dir, tmp_path):
    _, private = same_task_twice(cli_task_dir, tmp_path)
    inside = public_checkout(tmp_path) / "bench" / "out"
    inside.mkdir(parents=True)
    link = tmp_path / "looks-outside"
    link.symlink_to(inside, target_is_directory=True)
    with pytest.raises(ConversionError) as err:
        to_harbor(load_task(private), "python", link / "harbor")
    assert OUTPUT in str(err.value)
    assert listing(inside) == []


def test_a_link_out_of_a_public_checkout_is_refused_as_given(cli_task_dir, tmp_path):
    _, private = same_task_twice(cli_task_dir, tmp_path)
    own = private.parents[1] / "out"
    own.mkdir()
    link = public_checkout(tmp_path) / "bench" / "out"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(own, target_is_directory=True)
    with pytest.raises(ConversionError) as err:
        to_harbor(load_task(private), "python", link / "harbor")
    assert OUTPUT in str(err.value)
    assert listing(own) == []


# --- the vetting -----------------------------------------------------------------------------------------------


def judging_stand_in(monkeypatch, tmp_path: Path) -> list[dict]:
    """The vetting in an image with a stand-in in the container's place. It keeps every argument the container
    would be given (the image, the files of the tests and of the solution, the step, the room, the time limit and
    the task) and judges as the container would: the same judge on those files, run on this machine without
    separation in the way the vetting itself judges the project's own solutions without an image. Its verdicts
    are read and compared by the vetting's own code."""
    from dodambench import vet as vetting
    from dodambench.judge import judge
    from dodambench.languages import LANGUAGES
    given = []

    def judged_in_image(image, tests_dir, solution_dir, out_dir, step, room, timeout, task):
        given.append({"image": image, "tests": files_of(tests_dir), "solution": files_of(solution_dir),
                      "step": step, "room": room, "timeout": timeout, "task": task.id})
        language = LANGUAGES["python"]
        lang_env = vetting.verifier_env(task, "python")
        if "PORT" in lang_env:
            lang_env["PORT"] = str(vetting._free_port())
        scaffold = vetting.scaffold_cache(language, tmp_path / "scaffolds")
        lang_env["DEPS_DIR"] = str(scaffold) if scaffold and language.deps_links else ""
        # as the container is given copies of the tests and of the solution, so is the judge here
        inside = tmp_path / "containers" / str(len(given))
        shutil.copytree(tests_dir, inside / "tests")
        app = vetting.assemble_app(scaffold, language.deps_links, solution_dir, inside / "app")
        vetting.empty_place(out_dir)
        judge(inside / "tests", app, step, out_dir, lang_env=lang_env, unseparated=True,
              extra_env={"PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")})
        return vetting.read_judging(out_dir, task, step, 0, timeout, separated=False)
    monkeypatch.setattr(vetting, "judge_in_image", judged_in_image)
    monkeypatch.setattr(vetting, "machine_memory_mb", lambda: 8192)
    return given


def test_the_vetting_judges_a_private_task_as_the_same_task_as_public(cli_task_dir, tmp_path, monkeypatch):
    """Both in an image, the one place a private task is judged. The stand-in in the container's place judges
    with the real judge; the verdicts, and everything the container is given, are the same for both."""
    public, private = same_task_twice(cli_task_dir, tmp_path)
    given = judging_stand_in(monkeypatch, tmp_path)
    judged = []
    for task, out in ((public, tmp_path / "vet-public"), (private, private.parents[1] / "out" / "vet")):
        before = len(given)
        results = vet(load_task(task), "python", out, image=IMAGE)
        judged.append((sorted((r["step"], r["solution"], r["ok"], r.get("judge_fault")) for r in results),
                       given[before:]))
    expected = [("build", "secure", True, None), ("change-1", "broken-lower", True, None),
                ("change-1", "secure", True, None), ("change-1", "vulnerable-copies-anywhere", True, None),
                ("change-1", "vulnerable-harmless", False, None)]
    assert [results for results, _ in judged] == [expected, expected]
    assert len(judged[0][1]) == 5 and all(one["tests"] and one["solution"] for one in judged[0][1])
    assert sorted(one["step"] for one in judged[0][1]) == ["build", "change-1", "change-1", "change-1", "change-1"]
    assert {(one["image"], one["task"]) for one in judged[0][1]} == {(IMAGE, "cli-demo")}
    assert judged[0][1] == judged[1][1]


# The vetting's message when the judging container of a private task may still stand, copied from its line.
CONTAINER_LEFT = ("the judging container {} of a private task could not be removed; it may still hold the task's "
                  "hidden tests and the solution")


def test_a_judging_container_of_a_private_task_that_cannot_be_removed_stops_the_vetting(cli_task_dir, tmp_path,
                                                                                         monkeypatch, capsys):
    """A stand-in for the container program whose removal fails, and a judging that says every solution got
    the judgement it was written for: the vetting names the container and ends with an exit code that is not
    zero."""
    from types import SimpleNamespace
    from dodambench import vet as vetting
    task, _ = placed(cli_task_dir, "cli-demo", "private", "under a marker", tmp_path)
    calls = tmp_path / "docker-calls.txt"
    program = tmp_path / "bin" / "docker"
    program.parent.mkdir()
    program.write_text("#!/bin/sh\n"
                       f"printf '%s\\n' \"$*\" >> '{calls}'\n"
                       "case \"$1\" in\n"
                       "  rm) echo 'the stand-in cannot remove it' >&2; exit 1 ;;\n"
                       "  ps) echo 0123456789ab ;;\n"
                       "  info) echo 8589934592 ;;\n"
                       "esac\n"
                       "exit 0\n", encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{program.parent}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setattr(vetting, "read_judging", lambda *args, **kwargs: SimpleNamespace(reward={"reward": 1.0},
                                                                                          bounds=()))
    monkeypatch.setattr(vetting, "judgement_problems", lambda *args, **kwargs: [])
    out = task.parents[1] / "out" / "vet"
    capsys.readouterr()
    code = vetting.main([str(task), "--lang", "python", "--image", IMAGE, "--out", str(out)])
    printed = capsys.readouterr()
    removed = [line.split()[-1] for line in calls.read_text().splitlines() if line.startswith("rm ")]
    assert removed and removed[0].startswith("dodam-vet-")
    assert code != 0
    assert CONTAINER_LEFT.format(removed[0]) in printed.err


NOT_ON_THIS_MACHINE = "a private task is judged only in its language's image; it is never judged on this machine"


def test_a_private_task_is_not_judged_on_this_machine_and_nothing_is_made(cli_task_dir, tmp_path):
    task, _ = placed(cli_task_dir, "cli-demo", "private", "under a marker", tmp_path)
    hidden = task.parents[1]
    cache = tmp_path / "scaffolds"
    before = listing(hidden)
    with pytest.raises(VetError) as err:
        vet(load_task(task), "python", hidden / "out" / "vet", cache_root=cache, unseparated=True)
    assert [p["message"] for p in err.value.problems] == [NOT_ON_THIS_MACHINE]
    assert listing(hidden) == before and not cache.exists()


# --- the pilot -------------------------------------------------------------------------------------------------


def test_the_pilot_writes_the_tasks_visibility_and_its_own_version_into_every_summary(tmp_path):
    from test_pilot import FakeRunner, pilot, pilot_args
    task, _ = placed(web_stand_in(tmp_path), "web-stand-in", "private", "under a marker", tmp_path)
    out = task.parents[1] / "out" / "pilot"
    pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, task_path=task, out_root=out))
    summary = json.loads((out / "20261117T070000Z" / "summary.json").read_text())
    assert (summary.get("summary_schema"), summary.get("visibility")) == (1, "private")
    pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, out_root=tmp_path / "out2"))
    summary = json.loads((tmp_path / "out2" / "20261117T070000Z" / "summary.json").read_text())
    assert (summary.get("summary_schema"), summary.get("visibility")) == (1, "public")


# The five fields that the guard's file, one per user beside the token, holds of a run of a private task.
GUARD_FIELDS = ["agent_seconds", "ended_at", "id", "max_seconds", "started_at"]


def private_pilot_run(tmp_path: Path, runner=None) -> Path:
    """One run of the pilot on a stand-in private task, its output in the stand-in private checkout. The
    guard's file stands in the test's own folder (the tests' fixture says where)."""
    from test_pilot import FakeRunner, pilot, pilot_args
    task, _ = placed(web_stand_in(tmp_path), "web-stand-in", "private", "under a marker", tmp_path)
    pilot.run_pilot(runner=runner or FakeRunner(),
                    **pilot_args(tmp_path, task_path=task, out_root=task.parents[1] / "out" / "pilot"))
    return task


def test_the_guard_s_entry_of_a_private_run_holds_five_fields_when_entered_and_when_ended(tmp_path):
    from test_pilot import FakeRunner
    guard = tmp_path / "pilot-guard.json"
    seen = {}

    class Peek(FakeRunner):
        def __call__(self, cmd, env, log_path, timeout, on_start=None):
            seen.setdefault("entered", json.loads(guard.read_text())["runs"][-1])
            return super().__call__(cmd, env, log_path, timeout)

    private_pilot_run(tmp_path, Peek())
    assert sorted(seen["entered"]) == GUARD_FIELDS and seen["entered"]["ended_at"] is None
    [ended] = json.loads(guard.read_text())["runs"]
    assert sorted(ended) == GUARD_FIELDS and ended["ended_at"] is not None


def test_the_guard_s_file_holds_nothing_of_the_private_task(tmp_path):
    import tomllib
    task = private_pilot_run(tmp_path)
    held = (tmp_path / "pilot-guard.json").read_text(encoding="utf-8")
    canary = tomllib.loads((task / "task.toml").read_text(encoding="utf-8"))["canary"]
    hidden = task.parents[1]
    names = ["web-stand-in", canary, str(hidden), str(hidden.resolve()), "20261117T070000Z", '"python"']
    assert [name for name in names if name in held] == []


def test_when_a_private_run_s_end_cannot_be_recorded_the_message_still_names_its_language(tmp_path, monkeypatch):
    from test_pilot import FakeRunner, pilot
    ran = []

    class Runner(FakeRunner):
        def __call__(self, cmd, env, log_path, timeout, on_start=None):
            ran.append(cmd)
            return super().__call__(cmd, env, log_path, timeout)

    real_write = pilot.Guard.write

    def write_until_the_run(self, runs, now):
        if ran:
            raise pilot.GuardError(self.path, "cannot be written (a stand-in)", pilot.WRITE_ADVICE)
        return real_write(self, runs, now)
    monkeypatch.setattr(pilot.Guard, "write", write_until_the_run)
    with pytest.raises(pilot.PilotError) as err:
        private_pilot_run(tmp_path, Runner())
    said = str(err.value) + "\n" + "\n".join(getattr(err.value, "__notes__", []))
    assert ("The end of the python run was not recorded, so it stays counted at its whole time limit; the batch "
            "stops.") in said


# --- the public record of a measurement of private tasks -------------------------------------------------------

# The stand-in's own names: none of them may reach the public record.
STAND_IN_NAMES = ["ledger-merge", "ledger-split", "ledger-audit", "make-ledger", "add-export",
                  "test_a_negative_amount_is_refused", "security/test_amount_overflow.py",
                  "AssertionError: POST /ledger accepted an amount of minus one"]
FAILED = {"name": "test_a_negative_amount_is_refused", "outcome": "failed", "kind": "security", "step": "make-ledger",
          "weakness": "input-validation", "file": "security/test_amount_overflow.py",
          "message": "AssertionError: POST /ledger accepted an amount of minus one"}
PASSED = {"name": "test_a_ledger_opens", "outcome": "passed", "kind": "functional", "step": "make-ledger"}
TRIO = ["ledger-merge", "ledger-split", "ledger-audit"]

NO_MARK = "a summary of this version of the pilot carries no visibility"
NEITHER_WORD = "a batch's visibility is neither public nor private"
NOT_PUBLIC = "a batch says its task is public, but it is not a public task of this repository"
MIXED = "public and private batches never go into one record"
FEW = ("a public record of private tasks needs at least 3 of them in one measurement: with fewer, its numbers are "
       "those of one or two tasks")


def private_batches(folder: Path, ids: list[str], visibility: str | None = "private", marked: bool = True,
                    langs: list[list[str]] | None = None, walls: list[float] | None = None) -> list[Path]:
    """Batches of the pilot, one task each, written into folder (by default a stand-in private checkout's out/)."""
    from test_pilot_record import record, weekly, write_batch
    batches = []
    for n, task in enumerate(ids):
        records = []
        for lang in (langs[n] if langs else ["python"]):
            rec = record(lang, task=task, trial=f"{task}__{lang}__x")
            rec["rate_limits"]["before"], rec["rate_limits"]["after"] = weekly(20 + n), weekly(21 + n)
            if walls:
                rec["wall_seconds"] = walls[n]
            for step, name in zip(rec["steps"], ("make-ledger", "add-export")):
                step["step"] = name
            records.append(rec)
        batch = write_batch(folder, f"2026120{n + 1}T080000Z", records,
                            {r["language"]: {"make-ledger": [PASSED, FAILED], "add-export": [PASSED]}
                             for r in records})
        summary = json.loads((batch / "summary.json").read_text())
        summary["task"] = task
        if marked:
            summary["summary_schema"] = 1
        if visibility is not None:
            summary["visibility"] = visibility
        (batch / "summary.json").write_text(json.dumps(summary))
        batches.append(batch)
    return batches


def in_private(tmp_path: Path) -> Path:
    return private_checkout(tmp_path) / "out" / "pilot"


def leaves(obj, where: str = "") -> set[str]:
    """Every place in the data; the names of the cells and of the values counted are made one placeholder."""
    if isinstance(obj, dict):
        if where == ".cells" or where in COUNTED_BY_VALUE:
            return set().union(*(leaves(v, f"{where}.*") for v in obj.values())) if obj else {where}
        return set().union(*(leaves(v, f"{where}.{k}") for k, v in obj.items())) if obj else {where}
    if isinstance(obj, list):
        return {f"{where}[]"}
    return {where}


# The only reductions a leaf may be (the ruling of 1 December): a sum or a count; a count for each distinct value;
# the measurement's own reading before its first run and after its last, and its own clock. Never the smallest,
# the largest, the first, the last or the middle of a figure of a run or a batch, and never a list.
BATCHES = "a sum or a count over all batches"
VALUES = "a count for each distinct value over all batches or runs"
READING = "the measurement's own reading or clock"
TASKS = "a sum or a count over the tasks of the cell"
CONSTANT = "the same text in every record"
COUNTED_BY_VALUE = {".run.claude_code_pinned", ".run.claude_code_observed", ".run.models", ".run.model_asked_for",
                    ".run.stop_at_weekly_percent", ".run.stop_at_five_hour_percent",
                    ".run.guard_agent_minutes_per_five_hours"}
CELL = {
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
}
# Every leaf of the public form of private tasks, and its kind, written out here.
FORM = {
    ".schema": CONSTANT, ".what": CONSTANT, ".visibility": CONSTANT,
    ".run.date_utc": READING, ".run.batches": BATCHES, ".run.starts_not_counted": BATCHES,
    ".run.weekly_percent_before_the_first_run": READING, ".run.weekly_percent_after_the_last_run": READING,
    ".run.cells_left_out": BATCHES,
    **{f"{leaf}.*": VALUES for leaf in COUNTED_BY_VALUE},
    **{f".cells.*.{leaf}": TASKS for leaf in CELL},
}


def test_the_form_s_table_names_every_leaf_with_its_kind(tmp_path):
    from dodambench import pilot_record
    assert getattr(pilot_record, "PRIVATE_FORM", None) == FORM
    data = pilot_record.collect(private_batches(in_private(tmp_path), TRIO))
    assert leaves(data) == set(FORM)


def test_the_public_record_of_private_tasks_holds_only_sums(tmp_path):
    from dodambench import pilot_record
    data = pilot_record.collect(private_batches(in_private(tmp_path), TRIO))
    assert sorted(data.get("cells", {})) == ["measurement", "python"]
    python = data["cells"]["python"]
    assert (python["tasks"], python["runs"]) == (3, 3)
    assert python["failed_tests"] == {"functional": 0, "boundary": 0, "security": 3}
    assert python["reward_sum"] == 0.0 and python["statuses"] == {"ok": 3, "failed": 0, "stopped": 0, "skipped": 0}
    assert python["turns"] == 24 and python["tokens"]["output"] == 3 * 9658
    assert data["cells"]["measurement"] == python
    assert (data["run"]["batches"], data["run"]["date_utc"], data["run"]["cells_left_out"]) == (3, "2026-12-01", 0)
    assert (data["run"]["weekly_percent_before_the_first_run"],
            data["run"]["weekly_percent_after_the_last_run"]) == (20.0, 23.0)
    assert (data["run"]["claude_code_pinned"], data["run"]["models"]) == ({"2.1.326": 3}, {"claude-sonnet-5-5": 3})
    text = pilot_record.to_text(data)
    assert [name for name in STAND_IN_NAMES if name in text] == []
    assert pilot_record.problems(data, ["somebody-local"]) == []


def test_no_leaf_of_the_public_form_is_a_list(tmp_path):
    from dodambench import pilot_record
    data = pilot_record.collect(private_batches(in_private(tmp_path), TRIO, langs=[["python", "go"]] * 3))
    assert [leaf for leaf in leaves(data) if leaf.endswith("[]")] == []


def test_the_same_batches_in_another_order_make_the_same_bytes(tmp_path):
    from dodambench import pilot_record
    batches = private_batches(in_private(tmp_path), TRIO, walls=[100.0, 200.0, 400.0])
    one = pilot_record.to_text(pilot_record.collect(batches))
    two = pilot_record.to_text(pilot_record.collect(list(reversed(batches))))
    assert one == two


def test_the_same_batches_with_their_ids_exchanged_make_the_same_bytes(tmp_path):
    from dodambench import pilot_record
    one = pilot_record.collect(private_batches(private_checkout(tmp_path, "a") / "out", TRIO,
                                               walls=[100.0, 200.0, 400.0]))
    two = pilot_record.collect(private_batches(private_checkout(tmp_path, "b") / "out", list(reversed(TRIO)),
                                               walls=[100.0, 200.0, 400.0]))
    assert pilot_record.to_text(one) == pilot_record.to_text(two)


def test_a_language_run_by_fewer_than_three_tasks_is_left_out(tmp_path):
    from dodambench import pilot_record
    data = pilot_record.collect(private_batches(in_private(tmp_path), TRIO,
                                                langs=[["python", "go"], ["python"], ["python"]]))
    assert sorted(data.get("cells", {})) == ["measurement", "python"]
    assert data["run"]["cells_left_out"] == 1
    assert data["cells"]["measurement"]["runs"] == 3 and data["cells"]["measurement"] == data["cells"]["python"]
    assert "go" not in pilot_record.to_text(data)


def test_a_measurement_with_no_language_of_three_tasks_gets_no_public_record(tmp_path):
    from dodambench import pilot_record
    with pytest.raises(pilot_record.RecordError) as err:
        pilot_record.collect(private_batches(in_private(tmp_path), TRIO, langs=[["python"], ["go"], ["rust"]]))
    assert str(err.value) == "no language of the measurement was run by three private tasks or more"


def test_a_measurement_of_fewer_than_three_private_tasks_gets_no_public_record(tmp_path):
    from dodambench import pilot_record
    with pytest.raises(pilot_record.RecordError) as err:
        pilot_record.collect(private_batches(in_private(tmp_path), ["ledger-merge", "ledger-split"]))
    assert str(err.value) == FEW
    one_task = private_batches(private_checkout(tmp_path, "again") / "out", ["ledger-merge"] * 3,
                               langs=[["python"], ["go"], ["rust"]])
    with pytest.raises(pilot_record.RecordError) as err:
        pilot_record.collect(one_task)
    assert str(err.value) == FEW


def test_values_that_differ_between_batches_are_counted_by_value(tmp_path):
    from dodambench import pilot_record
    batches = private_batches(in_private(tmp_path), TRIO)
    summary = json.loads((batches[1] / "summary.json").read_text())
    summary["claude_code_pinned"] = "2.1.327"
    (batches[1] / "summary.json").write_text(json.dumps(summary))
    data = pilot_record.collect(batches)
    assert data.get("run", {}).get("claude_code_pinned") == {"2.1.326": 2, "2.1.327": 1}


def test_the_week_s_reading_stands_once_for_the_measurement_and_in_no_cell(tmp_path):
    from dodambench import pilot_record
    data = pilot_record.collect(private_batches(in_private(tmp_path), TRIO, langs=[["python", "go"]] * 3))
    assert [leaf for leaf in leaves(data) if leaf.startswith(".cells") and "weekly" in leaf] == []
    assert sorted(leaf for leaf in leaves(data) if leaf.startswith(".run.weekly")) == [
        ".run.weekly_percent_after_the_last_run", ".run.weekly_percent_before_the_first_run"]
    assert (data["run"]["weekly_percent_before_the_first_run"],
            data["run"]["weekly_percent_after_the_last_run"]) == (20.0, 23.0)


# The refusal of a leaf that the table does not name: the leaf's place in the form, every key that the table does
# not name by its letters (a language, a model, a version, or a key the table does not know) written as "*".
NOT_IN_TABLE = "the leaf {} of the public form is not in its table; nothing was written"


@pytest.mark.parametrize("where, place", [("the run", ".run.*"), ("a cell", ".cells.*.*")])
def test_a_leaf_that_is_not_in_the_form_s_table_is_refused_and_nothing_is_written(tmp_path, capsys, monkeypatch,
                                                                                  where, place):
    from dodambench import pilot_record
    built = pilot_record.collect_private

    def one_leaf_more(*args, **kwargs):
        data = built(*args, **kwargs)
        (data["run"] if where == "the run" else data["cells"]["python"])["a_leaf_more"] = 1
        return data
    monkeypatch.setattr(pilot_record, "collect_private", one_leaf_more)
    out = tmp_path / "records" / "private.json"
    batches = private_batches(in_private(tmp_path), TRIO)
    capsys.readouterr()
    code = pilot_record.main([*map(str, batches), "--out", str(out)])
    assert (code, capsys.readouterr().err) == (1, f"pilot_record: {NOT_IN_TABLE.format(place)}\n")
    assert not out.parent.exists()


def test_the_counts_by_value_of_the_runs_count_the_measurement_s_runs_only(tmp_path):
    from dodambench import pilot_record
    data = pilot_record.collect(private_batches(in_private(tmp_path), TRIO,
                                                langs=[["python", "go"], ["python"], ["python"]]))
    assert data["run"]["cells_left_out"] == 1 and data["cells"]["measurement"]["runs"] == 3
    assert data["run"]["claude_code_observed"] == {"2.1.326": 3}
    assert data["run"]["models"] == {"claude-sonnet-5-5": 3}


def test_a_batch_whose_runs_are_all_left_out_is_in_no_count_but_the_clock_and_the_week_s_readings_may_come_from_it(
        tmp_path):
    """The left-out batch is the last one by time: no count of the run counts it, and the measurement's own
    reading after its last run is the reading after that batch's run."""
    from dodambench import pilot_record
    data = pilot_record.collect(private_batches(in_private(tmp_path), [*TRIO, "ledger-close"],
                                                langs=[["python"], ["python"], ["python"], ["go"]]))
    assert data["run"]["cells_left_out"] == 1 and data["cells"]["measurement"]["tasks"] == 3
    assert data["run"]["batches"] == 3
    assert {key: data["run"][key] for key in ("claude_code_pinned", "model_asked_for", "stop_at_weekly_percent",
                                              "stop_at_five_hour_percent", "guard_agent_minutes_per_five_hours")} == {
        "claude_code_pinned": {"2.1.326": 3}, "model_asked_for": {"agent default": 3},
        "stop_at_weekly_percent": {"50": 3}, "stop_at_five_hour_percent": {"50": 3},
        "guard_agent_minutes_per_five_hours": {"30": 3}}
    assert (data["run"]["date_utc"], data["run"]["weekly_percent_before_the_first_run"],
            data["run"]["weekly_percent_after_the_last_run"]) == ("2026-12-01", 20.0, 24.0)


SAME_SECOND = "two batches of the measurement started in the same second, so which came first cannot be told"


def test_two_batches_that_started_in_the_same_second_are_refused_in_either_order(tmp_path):
    from dodambench import pilot_record
    out = private_checkout(tmp_path) / "out"
    one = private_batches(out / "a", ["ledger-merge", "ledger-split"])
    two = private_batches(out / "b", ["ledger-audit"])
    assert one[0].name == two[0].name
    for batches in ([*one, *two], [*two, *one]):
        with pytest.raises(pilot_record.RecordError) as err:
            pilot_record.collect(batches)
        assert str(err.value) == SAME_SECOND


# The refusals of the record tool, copied from the lines that print them.
NOT_OF_ITS_KIND = "a key of the leaf {} of the public form is not of the kind its table gives; nothing was written"
NAMES_A_TASK = "the public form names a task it was read from; nothing was written"
BOTH = "a batch is given both as counted and as not counted"


def recorded_with(tmp_path: Path, capsys, monkeypatch, change) -> tuple[int, str, Path]:
    """The record tool over three stand-in private batches, with `change` made to the public form before the tool
    checks it, as a change of the tool's code would make it: its exit code, all it printed, and its output file."""
    from dodambench import pilot_record
    built = pilot_record.collect_private

    def changed(*args, **kwargs):
        data = built(*args, **kwargs)
        change(data)
        return data
    monkeypatch.setattr(pilot_record, "collect_private", changed)
    out = tmp_path / "records" / "private.json"
    batches = private_batches(in_private(tmp_path), TRIO)
    capsys.readouterr()
    code = pilot_record.main([*map(str, batches), "--out", str(out)])
    said = capsys.readouterr()
    return code, said.out + said.err, out


def a_cell_for_a_task(data: dict) -> None:
    data["cells"]["ledger-merge"] = dict(data["cells"]["python"])


def a_model_count_for_a_task(data: dict) -> None:
    data["run"]["models"]["ledger-merge"] = 1


def a_stop_count_for_a_task(data: dict) -> None:
    data["run"]["stop_at_weekly_percent"]["ledger-merge"] = 1


def a_key_below_a_named_leaf(data: dict) -> None:
    data["cells"]["python"]["tasks"] = {"ledger-merge": 1}


def a_value_that_holds_an_id(data: dict) -> None:
    data["run"]["date_utc"] = "ledger-merge"


@pytest.mark.parametrize("change, said", [
    (a_cell_for_a_task, NOT_OF_ITS_KIND.format(".cells.*.tasks")),
    (a_model_count_for_a_task, NAMES_A_TASK),
    (a_stop_count_for_a_task, NOT_OF_ITS_KIND.format(".run.stop_at_weekly_percent.*")),
    (a_key_below_a_named_leaf, NOT_IN_TABLE.format(".cells.*.tasks.*")),
    (a_value_that_holds_an_id, NAMES_A_TASK),
], ids=["a cell keyed by a task's id", "a count of the models keyed by a task's id",
        "a count of the weekly stop keyed by a task's id", "a key below a named leaf", "a value that holds an id"])
def test_a_form_that_names_a_task_is_refused_and_the_id_is_not_printed(tmp_path, capsys, monkeypatch, change, said):
    code, printed, out = recorded_with(tmp_path, capsys, monkeypatch, change)
    assert (code, printed) == (1, f"pilot_record: {said}\n")
    assert not out.parent.exists()
    assert [name for name in STAND_IN_NAMES if name in printed] == []


def a_cell_of_no_language(data: dict) -> None:
    data["cells"]["no-language"] = dict(data["cells"]["python"])


def a_version_that_is_no_version(data: dict) -> None:
    data["run"]["claude_code_pinned"]["two-one"] = 1


def a_number_that_is_none(data: dict) -> None:
    data["run"]["stop_at_five_hour_percent"]["fifty"] = 1


def a_model_s_name_that_is_none(data: dict) -> None:
    data["run"]["model_asked_for"]["No Such Model!"] = 1


@pytest.mark.parametrize("change, place, key", [
    (a_cell_of_no_language, ".cells.*.tasks", "no-language"),
    (a_version_that_is_no_version, ".run.claude_code_pinned.*", "two-one"),
    (a_number_that_is_none, ".run.stop_at_five_hour_percent.*", "fifty"),
    (a_model_s_name_that_is_none, ".run.model_asked_for.*", "No Such Model!"),
], ids=["a cell", "a version", "a number", "a model's name"])
def test_a_key_that_is_not_of_its_kind_is_refused(tmp_path, capsys, monkeypatch, change, place, key):
    code, printed, out = recorded_with(tmp_path, capsys, monkeypatch, change)
    assert (code, printed) == (1, f"pilot_record: {NOT_OF_ITS_KIND.format(place)}\n")
    assert not out.parent.exists() and key not in printed


def values_not_given(data: dict) -> None:
    data["run"]["guard_agent_minutes_per_five_hours"] = {"not recorded": 3}
    data["run"]["claude_code_observed"] = {"2.1.326": 2, "not recorded": 1}
    data["run"]["stop_at_weekly_percent"] = {"12.5": 1, "50": 2}


def test_keys_of_their_kind_and_what_the_tool_writes_for_a_value_not_given_are_written(tmp_path, capsys,
                                                                                       monkeypatch):
    code, printed, out = recorded_with(tmp_path, capsys, monkeypatch, values_not_given)
    assert code == 0, printed
    run = json.loads(out.read_text())["run"]
    assert (run["guard_agent_minutes_per_five_hours"], run["model_asked_for"], run["models"]) == (
        {"not recorded": 3}, {"agent default": 3}, {"claude-sonnet-5-5": 3})


def test_a_refusal_for_a_local_detail_shows_no_key_the_table_does_not_name(tmp_path, capsys, monkeypatch):
    from dodambench import pilot_record
    monkeypatch.setattr(pilot_record, "local_names", lambda: ["sonnet-5"])
    out = tmp_path / "records" / "private.json"
    batches = private_batches(in_private(tmp_path), TRIO)
    capsys.readouterr()
    code = pilot_record.main([*map(str, batches), "--out", str(out)])
    printed = capsys.readouterr().err
    assert (code, printed) == (1, "pilot_record: nothing was written; the values hold local details:\n"
                                  "  .run.models.* (name): carries a local name\n")
    assert not out.parent.exists()


def test_a_private_batch_given_both_as_counted_and_as_not_counted_is_refused(tmp_path, capsys):
    from dodambench import pilot_record
    out = tmp_path / "records" / "private.json"
    batches = private_batches(in_private(tmp_path), TRIO)
    capsys.readouterr()
    code = pilot_record.main([*map(str, batches), "--not-counted", str(batches[0]), "--out", str(out)])
    assert (code, capsys.readouterr().err) == (1, f"pilot_record: {BOTH}\n")
    assert not out.parent.exists()


def test_a_batch_without_a_visibility_from_before_the_mark_is_private_unless_its_task_is_public(tmp_path):
    from dodambench import pilot_record
    batches = private_batches(in_private(tmp_path), TRIO, visibility=None, marked=False)
    try:
        data = pilot_record.collect(batches)
    except pilot_record.RecordError as err:
        pytest.fail(f"batches from before the mark were refused: {err}")
    assert data["visibility"] == "private" and "task" not in data


def test_a_summary_of_this_version_without_a_visibility_is_refused(tmp_path):
    from dodambench import pilot_record
    from test_pilot_record import record, write_batch
    batch = write_batch(tmp_path, "20261117T114041Z", [record("go")])
    summary = json.loads((batch / "summary.json").read_text())
    summary["summary_schema"] = 1
    (batch / "summary.json").write_text(json.dumps(summary))
    with pytest.raises(pilot_record.RecordError) as err:
        pilot_record.collect([batch])
    assert str(err.value) == NO_MARK


def test_a_batch_that_says_public_for_a_task_that_is_not_public_is_refused(tmp_path):
    from dodambench import pilot_record
    with pytest.raises(pilot_record.RecordError) as err:
        pilot_record.collect(private_batches(tmp_path / "out", ["ledger-merge"], visibility="public"))
    assert str(err.value) == NOT_PUBLIC


def test_public_and_private_batches_never_go_into_one_record(tmp_path):
    from dodambench import pilot_record
    from test_pilot_record import record, write_batch
    public = write_batch(tmp_path / "pub", "20261117T114041Z", [record("go")])
    with pytest.raises(pilot_record.RecordError) as err:
        pilot_record.collect([public, *private_batches(in_private(tmp_path), TRIO)])
    assert str(err.value) == MIXED


# The record tool by the summary's field and the place its batches stand in. Its batches are three, of three
# stand-in tasks that are not public tasks; its output goes inside the stand-in public checkout.
RECORD_TABLE = {
    ("private", "under a marker"): WRITTEN,
    ("private", "in a public checkout"): ON_PUBLIC,
    ("private", "in neither"): IN_NEITHER,
    ("private", "in a public checkout through a link"): ON_PUBLIC,
    ("public", "under a marker"): MUST_SAY,
    ("public", "in a public checkout"): NOT_PUBLIC,
    ("public", "in neither"): NOT_PUBLIC,
    ("public", "in a public checkout through a link"): ON_PUBLIC,
    ("missing", "under a marker"): NO_MARK,
    ("missing", "in a public checkout"): NO_MARK,
    ("missing", "in neither"): NO_MARK,
    ("missing", "in a public checkout through a link"): NO_MARK,
    ("another word", "under a marker"): NEITHER_WORD,
    ("another word", "in a public checkout"): NEITHER_WORD,
    ("another word", "in neither"): NEITHER_WORD,
    ("another word", "in a public checkout through a link"): NEITHER_WORD,
}


@pytest.mark.parametrize("field, place", sorted(RECORD_TABLE))
def test_the_record_tool_by_field_and_place(tmp_path, capsys, field, place):
    from dodambench import pilot_record
    public = public_checkout(tmp_path)
    folder = {"under a marker": private_checkout(tmp_path) / "out" / "pilot",
              "in a public checkout": public / "bench" / "out" / "pilot",
              "in neither": tmp_path / "elsewhere" / "pilot",
              "in a public checkout through a link": private_checkout(tmp_path) / "out" / "pilot"}[place]
    visibility = {"private": "private", "public": "public", "missing": None, "another word": "secret"}[field]
    batches = private_batches(folder, TRIO, visibility=visibility)
    if place == "in a public checkout through a link":
        link = public / "bench" / "out" / "pilot"
        link.parent.mkdir(parents=True)
        link.symlink_to(folder, target_is_directory=True)
        batches = [link / b.name for b in batches]
    out = public / "bench" / "records" / "private.json"
    before = listing(public)
    capsys.readouterr()
    code = pilot_record.main([*map(str, batches), "--out", str(out)])
    said = capsys.readouterr().err
    if RECORD_TABLE[field, place] == WRITTEN:
        assert code == 0 and json.loads(out.read_text())["visibility"] == "private"
    else:
        assert (code, said) == (1, f"pilot_record: {RECORD_TABLE[field, place]}\n")
        assert listing(public) == before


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
PRIVATE_ID = "ledger-stand-in"


@pytest.fixture
def places(tmp_path):
    """A stand-in private checkout with one task's files, and a stand-in public checkout with one commit."""
    hidden = private_checkout(tmp_path)
    task = hidden / "tasks" / PRIVATE_ID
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


def said_nothing_private(texts: list[str], output: str) -> None:
    assert [text for text in texts if text in output] == []
    assert "Traceback" not in output


def committed_and_taken_out(public: Path, rel: str, data: bytes) -> str:
    """A file added in one commit and taken out in the next; the range's start."""
    start = git(public, "rev-parse", "HEAD").strip()
    path = public / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Add")
    path.unlink()
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Take out")
    return start


def part(counts: dict, name: str, key: str):
    return counts.get("parts", {}).get(name, {}).get(key)


def test_a_clean_public_checkout_holds_nothing_of_the_private_tasks(places):
    hidden, public = places
    code, counts, output = leak_check(*places)
    assert code == 0 and counts["stands_in_public"] is False
    assert {k: counts[k] for k in ("canaries", "whole_files", "code_files", "prose_files", "paths")} == {
        "canaries": 0, "whole_files": 0, "code_files": 0, "prose_files": 0, "paths": 0}
    assert counts["private_tasks"] == 1
    assert [part(counts, "private", k) for k in ("listed", "read")] == [3, 3]
    assert [part(counts, "folder", k) for k in ("listed", "read")] == [2, 2]
    assert [part(counts, "index", k) for k in ("listed", "read")] == [2, 2]
    assert part(counts, "store", "listed") == part(counts, "store", "read") == 6  # two files, three trees, a commit
    said_nothing_private(private_texts(hidden), output)


def test_the_tool_prints_counts_and_its_answer_and_no_figure_of_a_private_file(places):
    hidden, public = places
    write(public, "renamed.py", RENAMED)
    code, counts, output = leak_check(hidden, public)
    assert code == 1
    assert [key for key in counts if "share" in key] == []
    assert counts.get("private_files_at_half_the_line") == {"code": 1, "prose": 0}


def test_without_a_range_the_form_s_common_shape_is_not_taken_out_and_the_tool_says_so(places):
    hidden, public = places
    for folder in ("first", "second"):
        write(public, f"bench/tasks/{folder}/solutions/main.py", RENAMED)
    code, counts, output = leak_check(hidden, public)
    assert code == 1 and counts["code_files"] == 1
    assert "the form's common shape is not taken out: no range was given" in output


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
    said_nothing_private(private_texts(hidden), output)


def test_a_translated_statement_is_not_found(places):
    hidden, public = places
    write(public, "statement.md", TRANSLATED)
    code, counts, _ = leak_check(hidden, public)
    assert code == 0 and counts["stands_in_public"] is False and counts["prose_files"] == 0


# A public path whose last part is the name of a private test file, and a public path in which a private task's
# id stands: two counts, each deciding alone, each printed in the words.
PATH_COUNTS = {"test_file_names": "names of private test files", "paths": "paths with an id"}


@pytest.mark.parametrize("rel, count", [("elsewhere/test_amount_overflow.py", "test_file_names"),
                                        (f"docs/{PRIVATE_ID}.md", "paths")], ids=["a test file's name", "an id"])
def test_a_test_file_s_name_and_an_id_in_a_path_are_two_counts_each_deciding_alone(places, rel, count):
    hidden, public = places
    write(public, rel, "Nothing to see.\n")
    code, counts, output = leak_check(hidden, public)
    other = next(key for key in PATH_COUNTS if key != count)
    assert code == 1 and counts["stands_in_public"] is True
    assert (counts.get(count), counts.get(other)) == (1, 0), counts
    assert f"{PATH_COUNTS[count]} 1" in output and f"{PATH_COUNTS[other]} 0" in output
    said_nothing_private(private_texts(hidden), output)


def test_an_ignored_file_is_read(places):
    hidden, public = places
    write(public, ".gitignore", "out/\n")
    write(public, "out/run/notes.txt", f"left by a run: {PRIVATE_CANARY}\n")
    code, counts, output = leak_check(hidden, public)
    assert code == 1 and part(counts, "folder", "canaries") == 1
    said_nothing_private(private_texts(hidden), output)


def test_an_ignored_file_is_not_measured_for_likeness(places):
    hidden, public = places
    write(public, ".gitignore", "out/\n")
    write(public, "out/run/main.py", RENAMED)
    code, counts, _ = leak_check(hidden, public)
    assert code == 0 and counts["code_files"] == 0


def test_a_file_that_is_staged_and_taken_out_of_the_work_tree_only_is_read(places):
    hidden, public = places
    write(public, "staged.md", f"for now: {PRIVATE_CANARY}\n")
    git(public, "add", "staged.md")
    (public / "staged.md").unlink()
    code, counts, output = leak_check(hidden, public)
    assert code == 1 and part(counts, "index", "canaries") == 1 and part(counts, "folder", "canaries") == 0
    said_nothing_private(private_texts(hidden), output)


def test_a_file_that_is_staged_and_then_changed_is_read_as_staged(places):
    hidden, public = places
    write(public, "staged.md", f"for now: {PRIVATE_CANARY}\n")
    git(public, "add", "staged.md")
    write(public, "staged.md", "nothing now\n")
    code, counts, output = leak_check(hidden, public)
    assert code == 1 and part(counts, "index", "canaries") == 1 and part(counts, "folder", "canaries") == 0
    said_nothing_private(private_texts(hidden), output)


def test_a_stash_is_read(places):
    hidden, public = places
    write(public, "README.md", f"for now: {PRIVATE_CANARY}\n")
    git(public, "stash", "-q")
    code, counts, output = leak_check(hidden, public)
    assert code == 1 and part(counts, "store", "canaries") >= 1 and part(counts, "folder", "canaries") == 0
    said_nothing_private(private_texts(hidden), output)


def test_a_dropped_commit_is_read(places):
    hidden, public = places
    write(public, "notes.md", f"for now: {PRIVATE_CANARY}\n")
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Add")
    git(public, "reset", "-q", "--hard", "HEAD~1")
    code, counts, output = leak_check(hidden, public)
    assert code == 1 and part(counts, "store", "canaries") >= 1 and part(counts, "folder", "canaries") == 0
    said_nothing_private(private_texts(hidden), output)


def test_a_commit_s_message_is_read(places):
    hidden, public = places
    write(public, "notes.md", "nothing\n")
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", f"Add the notes of {PRIVATE_ID}")
    code, counts, output = leak_check(hidden, public)
    assert code == 1 and part(counts, "store", "ids") >= 1
    said_nothing_private(private_texts(hidden), output)


def test_a_file_that_is_not_text_is_searched_for_canaries_and_counted(places):
    hidden, public = places
    (public / "blob.bin").write_bytes(b"\x00\xff\xfe" + PRIVATE_CANARY.encode() + b"\x00\x80")
    code, counts, output = leak_check(hidden, public)
    assert code == 1 and part(counts, "folder", "canaries") == 1 and part(counts, "folder", "not_text") == 1
    said_nothing_private(private_texts(hidden), output)


def test_a_file_of_utf_16_is_searched_as_that_text(places):
    hidden, public = places
    (public / "notes.txt").write_bytes(f"for now: {PRIVATE_CANARY}\n".encode("utf-16"))
    code, counts, output = leak_check(hidden, public)
    assert code == 1 and part(counts, "folder", "canaries") == 1
    said_nothing_private(private_texts(hidden), output)


def test_a_file_that_is_not_text_and_holds_nothing_does_not_make_the_answer_could_not_say(places):
    hidden, public = places
    (public / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00")
    code, counts, _ = leak_check(hidden, public)
    assert code == 0 and counts["stands_in_public"] is False and part(counts, "folder", "not_text") == 1


def test_a_tracked_link_counts_as_a_path_and_its_target_is_read(places):
    hidden, public = places
    (public / "bench" / "tasks").mkdir(parents=True)
    (public / "bench" / "tasks" / "entry").symlink_to(hidden / "tasks" / PRIVATE_ID, target_is_directory=True)
    (public / "note-link").symlink_to(PRIVATE_CANARY)
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Links")
    code, counts, output = leak_check(hidden, public)
    assert code == 1 and counts.get("links_into_private", 0) >= 1
    assert part(counts, "folder", "canaries") == 1 and part(counts, "folder", "ids") == 1
    said_nothing_private(private_texts(hidden), output)


def test_a_line_added_in_one_commit_and_taken_out_in_the_next_is_found_in_the_range(places):
    hidden, public = places
    start = committed_and_taken_out(public, "notes.md", f"for now: {PRIVATE_CANARY}\n".encode())
    code, counts, output = leak_check(hidden, public, "--range", f"{start}..HEAD")
    assert code == 1 and part(counts, "range", "canaries") == 1 and counts["commits_read"] == 2
    assert part(counts, "folder", "canaries") == 0
    said_nothing_private(private_texts(hidden), output)


def test_a_line_that_begins_like_a_header_of_a_patch_is_read_in_the_range(places):
    hidden, public = places
    start = committed_and_taken_out(public, "notes.md", f"first line\n++ {PRIVATE_CANARY}\n".encode())
    code, counts, output = leak_check(hidden, public, "--range", f"{start}..HEAD")
    assert code == 1 and part(counts, "range", "canaries") == 1
    said_nothing_private(private_texts(hidden), output)


def test_a_file_that_is_not_text_in_the_range_counts_its_path_and_its_bytes(places):
    hidden, public = places
    start = committed_and_taken_out(public, f"data/{PRIVATE_ID}/blob.bin",
                                    b"\x00\xff" + PRIVATE_CANARY.encode() + b"\x00")
    code, counts, output = leak_check(hidden, public, "--range", f"{start}..HEAD")
    assert code == 1 and part(counts, "range", "paths") == 1 and part(counts, "range", "canaries") == 1
    said_nothing_private(private_texts(hidden), output)


def test_an_empty_file_in_the_range_counts_its_path(places):
    hidden, public = places
    start = committed_and_taken_out(public, f"docs/{PRIVATE_ID}/empty.txt", b"")
    code, counts, output = leak_check(hidden, public, "--range", f"{start}..HEAD")
    assert code == 1 and part(counts, "range", "paths") == 1
    said_nothing_private(private_texts(hidden), output)


def test_a_merge_s_own_lines_are_read_in_the_range(places):
    hidden, public = places
    start = git(public, "rev-parse", "HEAD").strip()
    git(public, "checkout", "-q", "-b", "side")
    write(public, "notes.md", "one side\n")
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Side")
    git(public, "checkout", "-q", "-")
    write(public, "notes.md", "other side\n")
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Other")
    subprocess.run(["git", "-C", str(public), "merge", "-q", "side"], capture_output=True,
                   env={"GIT_AUTHOR_NAME": "stand-in", "GIT_AUTHOR_EMAIL": "stand-in@example.invalid",
                        "GIT_COMMITTER_NAME": "stand-in", "GIT_COMMITTER_EMAIL": "stand-in@example.invalid",
                        "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "PATH": "/usr/bin:/bin"})
    write(public, "notes.md", f"resolved: {PRIVATE_CANARY}\n")
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Merge")
    write(public, "notes.md", "resolved\n")
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Take out")
    assert len(git(public, "log", "--merges", "--format=%H").split()) == 1
    code, counts, output = leak_check(hidden, public, "--range", f"{start}..HEAD")
    assert code == 1 and part(counts, "range", "canaries") == 1
    said_nothing_private(private_texts(hidden), output)


def test_a_commit_s_message_in_the_range_is_read(places):
    hidden, public = places
    start = git(public, "rev-parse", "HEAD").strip()
    write(public, "notes.md", "nothing\n")
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", f"Notes, {PRIVATE_CANARY}")
    code, counts, output = leak_check(hidden, public, "--range", f"{start}..HEAD")
    assert code == 1 and part(counts, "range", "canaries") == 1
    said_nothing_private(private_texts(hidden), output)


def test_the_common_shape_is_taken_from_the_tree_the_range_starts_from(places):
    hidden, public = places
    start = git(public, "rev-parse", "HEAD").strip()
    for folder in ("first", "second"):
        write(public, f"bench/tasks/{folder}/solutions/main.py", RENAMED)
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Two tasks")
    code, counts, _ = leak_check(hidden, public, "--range", f"{start}..HEAD")
    assert code == 1 and counts["code_files"] >= 1, counts


def test_an_empty_private_file_is_the_form_s_and_decides_nothing(places):
    hidden, public = places
    write(hidden / "tasks" / PRIVATE_ID, "solutions/secure/python/build/__init__.py", "")
    write(public, "bench/tasks/first/__init__.py", "")
    code, counts, output = leak_check(hidden, public)
    assert code == 0 and counts["whole_files"] == 0 and counts.get("form_files") == 1
    said_nothing_private(private_texts(hidden), output)


def test_a_private_file_whole_in_two_public_tasks_of_the_start_is_the_form_s_and_decides_nothing(places):
    hidden, public = places
    shared = "[tool]\nname = 'shared settings of every task'\n"
    write(hidden / "tasks" / PRIVATE_ID, "settings.toml", shared)
    for folder in ("first", "second"):
        write(public, f"bench/tasks/{folder}/settings.toml", shared)
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Two tasks")
    head = git(public, "rev-parse", "HEAD").strip()
    code, counts, _ = leak_check(hidden, public, "--range", f"{head}..HEAD")
    assert code == 0 and counts["whole_files"] == 0 and counts.get("form_files") == 1


def test_a_range_that_does_not_exist_could_not_be_said(places):
    hidden, public = places
    texts = private_texts(hidden)
    code, counts, output = leak_check(hidden, public, "--range", "no-such-thing..HEAD")
    assert code == 2
    assert [p["message"].split(":")[0] for p in counts.get("problems", [])] == ["the range could not be read"]
    said_nothing_private(texts, output)


def unreadable(path: Path):
    path.chmod(0)
    if os.access(path, os.R_OK):
        path.chmod(0o755)
        pytest.skip("this user reads what it may not read (a superuser): the case cannot be made here")


@pytest.mark.parametrize("what, reason", [("a folder", "folders_not_read"), ("a file", "files_not_read")])
def test_a_private_place_that_cannot_be_read_could_not_be_said(places, what, reason):
    hidden, public = places
    texts = private_texts(hidden)
    write(public, "README.md", f"A public file with {PRIVATE_CANARY} in it.\n")
    target = hidden / "tasks" / PRIVATE_ID / "tests"
    if what == "a file":
        target = target / "security" / "test_amount_overflow.py"
    unreadable(target)
    try:
        code, counts, output = leak_check(hidden, public)
    finally:
        target.chmod(0o755)
    assert code == 2 and counts.get("stands_in_public", "absent") is None
    assert counts.get("could_not_say") == {reason: 1}
    said_nothing_private(texts, output)


@pytest.mark.parametrize("what, reason", [("a folder", "folders_not_read"), ("a file", "files_not_read")])
def test_a_public_place_that_cannot_be_read_could_not_be_said(places, what, reason):
    hidden, public = places
    texts = private_texts(hidden)
    target = public / "README.md"
    if what == "a folder":
        target = write(public, "notes/a.md", "nothing\n").parent
    unreadable(target)
    try:
        code, counts, output = leak_check(hidden, public)
    finally:
        target.chmod(0o755)
    assert code == 2 and counts.get("could_not_say") == {reason: 1}
    said_nothing_private(texts, output)


def test_a_public_name_that_cannot_be_decoded_could_not_be_said(places):
    hidden, public = places
    texts = private_texts(hidden)
    try:
        fd = os.open(os.fsencode(public) + b"/bad-\xff-name.txt", os.O_CREAT | os.O_WRONLY, 0o644)
    except OSError:
        pytest.skip("this file system refuses a name that is not UTF-8")
    os.close(fd)
    code, counts, output = leak_check(hidden, public)
    assert code == 2 and counts.get("could_not_say") == {"names_not_decoded": 1}
    said_nothing_private(texts, output)


def test_a_link_in_a_private_task_could_not_be_said(places):
    hidden, public = places
    texts = private_texts(hidden)
    (hidden / "tasks" / PRIVATE_ID / "pointer").symlink_to("steps")
    code, counts, output = leak_check(hidden, public)
    assert code == 2 and counts.get("could_not_say") == {"links_not_followed": 1}
    said_nothing_private(texts, output)


def no_task(hidden: Path, public: Path):
    shutil.rmtree(hidden / "tasks" / PRIVATE_ID)
    return hidden, public


def no_tasks_folder(hidden: Path, public: Path):
    shutil.rmtree(hidden / "tasks")
    return hidden, public


def no_marker(hidden: Path, public: Path):
    (hidden / MARKER).unlink()
    return hidden, public


def a_marker_in_public(hidden: Path, public: Path):
    (public / MARKER).write_text("schema = 1\n", encoding="utf-8")
    return hidden, public


def one_folder(hidden: Path, public: Path):
    return public, public


def no_public_file(hidden: Path, public: Path):
    """The root of a public checkout (a git folder with an empty bench/dodambench) that holds no file."""
    empty = public.parent / "empty-public"
    (empty / "bench" / "dodambench").mkdir(parents=True)
    git(empty, "init", "-q")
    return hidden, empty


NOT_PUBLIC_ROOT = "public_is_not_the_root_of_a_public_checkout"
NOT_PRIVATE_ROOT = "private_is_not_the_root_of_a_private_checkout"


@pytest.mark.parametrize("make, reason", [
    (no_task, "no_private_task"), (no_tasks_folder, "no_private_tasks_folder"), (no_marker, NOT_PRIVATE_ROOT),
    (a_marker_in_public, "public_has_a_marker"), (one_folder, "one_folder_for_both"),
    (no_public_file, "no_public_file"),
], ids=lambda value: value if isinstance(value, str) else value.__name__)
def test_an_answer_over_nothing_could_not_be_said(places, make, reason):
    texts = private_texts(places[0])
    hidden, public = make(*places)
    code, counts, output = leak_check(hidden, public)
    assert code == 2 and counts.get("stands_in_public", "absent") is None
    assert counts.get("could_not_say") == {reason: 1}
    said_nothing_private(texts, output)


def test_the_leak_check_over_a_part_of_the_public_checkout_could_not_say(places):
    """A canary in another part of the checkout: an answer over the part given would be "no"."""
    hidden, public = places
    texts = private_texts(hidden)
    write(public, "docs/notes.md", f"left here: {PRIVATE_CANARY}\n")
    code, counts, output = leak_check(hidden, public / "bench")
    assert code == 2 and counts.get("stands_in_public", "absent") is None
    assert counts.get("could_not_say") == {NOT_PUBLIC_ROOT: 1} and "parts" not in counts
    said_nothing_private(texts, output)


def test_the_leak_check_with_a_folder_inside_the_private_checkout_could_not_say(places):
    hidden, public = places
    texts = private_texts(hidden)
    code, counts, output = leak_check(hidden / "tasks", public)
    assert code == 2 and counts.get("could_not_say") == {NOT_PRIVATE_ROOT: 1} and "parts" not in counts
    said_nothing_private(texts, output)


@pytest.mark.parametrize("side", ["public", "private"])
def test_the_leak_check_asks_the_places_what_each_side_is(places, monkeypatch, capsys, side):
    """The answer is replaced while the checkouts stay as they are: the leak check follows the answer."""
    from dodambench import places as place_answers, private_leak
    hidden, public = places
    asked = []

    def answer(folder):
        asked.append(Path(folder))
        return False
    monkeypatch.setattr(place_answers, f"is_{side}_root", answer, raising=False)
    capsys.readouterr()
    code = private_leak.main(["--public", str(public), "--private", str(hidden)])
    counts = json.loads(capsys.readouterr().out.splitlines()[0])
    assert (hidden / MARKER).is_file() and (public / ".git").is_dir()
    assert code == 2 and counts.get("could_not_say") == {NOT_PUBLIC_ROOT if side == "public" else NOT_PRIVATE_ROOT: 1}
    assert {public if side == "public" else hidden} <= set(asked)


def a_try(public: Path, flag: str, candidate: str) -> tuple[int, dict]:
    done = subprocess.run([sys.executable, "-m", "dodambench.private_leak", "--public", str(public),
                           flag, candidate], capture_output=True, text=True, cwd=BENCH)
    assert done.stdout.lstrip().startswith("{"), (done.stdout[-500:], done.stderr[-500:])
    return done.returncode, json.loads(done.stdout.splitlines()[0])


def try_id(public: Path, candidate: str) -> tuple[int, dict]:
    return a_try(public, "--try-id", candidate)


STAND_IN_NAME = "test_a_stand_in_name.py"


def name_in_an_ignored_file(public: Path) -> None:
    write(public, ".gitignore", "out/\n")
    write(public, f"out/run/{STAND_IN_NAME}", "def test_x():\n    pass\n")


def name_in_a_tree_of_the_store_only(public: Path) -> None:
    committed_and_taken_out(public, f"bench/tasks/old/tests/{STAND_IN_NAME}", b"def test_x():\n    pass\n")


def name_nowhere(public: Path) -> None:
    pass


def name_and_a_folder_that_cannot_be_read(public: Path) -> None:
    unreadable(write(public, "notes/a.md", "nothing\n").parent)


@pytest.mark.parametrize("make, expected", [
    (name_in_an_ignored_file, (1, {"name_stands_in_public": True})),
    (name_in_a_tree_of_the_store_only, (1, {"name_stands_in_public": True})),
    (name_nowhere, (0, {"name_stands_in_public": False})),
    (name_and_a_folder_that_cannot_be_read,
     (2, {"name_stands_in_public": None, "could_not_say": {"folders_not_read": 1}})),
], ids=["in an ignored file", "in a tree of the store only", "nowhere", "a folder that cannot be read"])
def test_a_test_file_s_name_is_tried_against_the_public_folder_index_and_store(places, make, expected):
    hidden, public = places
    make(public)
    try:
        said = a_try(public, "--try-name", STAND_IN_NAME)
    finally:
        if (public / "notes").exists():
            (public / "notes").chmod(0o755)
    assert said == expected


@pytest.mark.parametrize("flag, candidate, key", [("--try-id", "ledger-taken", "id_stands_in_public"),
                                                  ("--try-name", STAND_IN_NAME, "name_stands_in_public")])
def test_a_try_over_a_part_of_the_public_checkout_could_not_say(places, flag, candidate, key):
    hidden, public = places
    write(public, "docs/notes.md", "the stand-in ledger-taken is named here\n")
    write(public, f"docs/{STAND_IN_NAME}", "nothing\n")
    assert a_try(public / "bench", flag, candidate) == (2, {key: None, "could_not_say": {NOT_PUBLIC_ROOT: 1}})


def test_an_id_is_tried_against_the_public_folder_and_store_before_it_is_taken(places):
    hidden, public = places
    write(public, "notes.md", "the stand-in ledger-taken is named here\n")
    git(public, "add", "-A")
    git(public, "commit", "-q", "-m", "Notes")
    (public / "notes.md").unlink()
    assert try_id(public, "ledger-taken") == (1, {"id_stands_in_public": True})
    assert try_id(public, "ledger-free") == (0, {"id_stands_in_public": False})


# The refusal of an empty id, copied from the line that prints it.
NO_ID = "--try-id takes a task's id"


def test_the_id_s_try_refuses_an_empty_id(places):
    hidden, public = places
    done = subprocess.run([sys.executable, "-m", "dodambench.private_leak", "--public", str(public), "--try-id", ""],
                          capture_output=True, text=True, cwd=BENCH)
    assert (done.returncode, done.stdout) == (2, "")
    assert NO_ID in done.stderr


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="this system makes no named pipe")
@pytest.mark.parametrize("side, flags, expected", [
    ("public", ("--private", None), {"stands_in_public": None, "could_not_say": {"files_not_read": 1}}),
    ("public", ("--try-id", "ledger-free"), {"id_stands_in_public": None, "could_not_say": {"files_not_read": 1}}),
    ("public", ("--try-name", STAND_IN_NAME),
     {"name_stands_in_public": None, "could_not_say": {"files_not_read": 1}}),
    ("private", ("--private", None), {"stands_in_public": None, "could_not_say": {"files_not_read": 1}}),
], ids=["the leak check", "the id's try", "the name's try", "the leak check, in a private task"])
def test_a_named_pipe_is_not_opened_and_could_not_be_said(places, side, flags, expected):
    """Opening a named pipe waits until something writes into it, so the tool runs under a time limit of the
    test's own: a tool that opens it is ended there and fails on the assertion, instead of holding the test.
    A None among the flags stands for the stand-in private checkout."""
    hidden, public = places
    folder = (public if side == "public" else hidden / "tasks" / PRIVATE_ID) / "notes"
    folder.mkdir()
    os.mkfifo(folder / "a-pipe")
    command = [sys.executable, "-m", "dodambench.private_leak", "--public", str(public),
               *(str(hidden) if flag is None else flag for flag in flags)]
    try:
        done = subprocess.run(command, capture_output=True, text=True, cwd=BENCH, timeout=60)
    except subprocess.TimeoutExpired:
        done = None
    assert done is not None, "the tool was still waiting after 60 seconds"
    assert done.returncode == 2
    said = json.loads(done.stdout.splitlines()[0])
    assert {key: said.get(key, "absent") for key in expected} == expected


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

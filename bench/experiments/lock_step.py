"""On the side branch only, never merged: the frame's own locks, which the breaking rule does not break. Each one
below is emptied in a copy of the tree, one at a time (a with becomes an empty context, a flock becomes pass), and the
named tests run on that copy; the outcome is printed as pytest gives it."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FRAME = "bench/dodambench/frame.py"
LINES = "tests/test_frame_lines.py::"
CLOSES = LINES + "test_two_closes_at_once_only_one_gets_past_the_check"
ORDER = LINES + "test_no_sender_is_inside_its_send_when_the_program_is_marked_ended_or_reaped"
MARK = LINES + "test_the_mark_waits_for_a_stop_between_its_term_and_the_record_of_its_deadline"
BOTH = LINES + "test_two_changes_of_the_record_at_once_are_both_kept"
BOUND = LINES + "test_while_another_holds_the_record_past_its_bound_a_start_is_refused_and_a_stop_goes_on"
SECOND = "tests/test_frame.py::test_a_second_batch_waits_and_is_then_refused_with_the_holders_process"
EMPTY = "with contextlib.nullcontext():"
FLOCK = "fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)"
BREAKS = [
    (1387, "with self._entry:", EMPTY, "the entry of close", [CLOSES]),
    (1677, "with reaping:", EMPTY, "signal_group", [ORDER]),
    (1687, "with reaping:", EMPTY, "end_child", [MARK]),
    (1712, "with reaping:", EMPTY, "the mark in end_what_is_left", [ORDER]),
    (868, FLOCK, "pass", "the record's lock", [BOTH, BOUND]),
    (1245, FLOCK, "pass", "the opening's lock", [SECOND]),
]


def main() -> int:
    for line, before, after, where, tests in BREAKS:
        with tempfile.TemporaryDirectory(prefix="dodam-locks-", ignore_cleanup_errors=True) as tmp:
            copy = Path(tmp) / "repo"
            shutil.copytree(ROOT, copy, symlinks=True,
                            ignore=shutil.ignore_patterns(".git", ".harbor-venv", "__pycache__", "node_modules"))
            path = copy / FRAME
            lines = path.read_text(encoding="utf-8").split("\n")
            text = lines[line - 1]
            if text.strip().split("  #")[0].strip() != before:
                print(f"frame.py:{line} is {text.strip()!r}, not {before!r}", flush=True)
                return 2
            lines[line - 1] = text.replace(before, after)
            path.write_text("\n".join(lines), encoding="utf-8")
            env = {**os.environ, "PYTHONPYCACHEPREFIX": str(Path(tmp) / "pycache"), "PYTHONUNBUFFERED": "1"}
            done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rfEs", "-p", "no:cacheprovider",
                                   f"--basetemp={Path(tmp) / 'base'}", *tests], cwd=copy / "bench", env=env,
                                  capture_output=True, text=True, timeout=600)
            print(f"== frame.py:{line} ({where}): {before!r} -> {after!r}; {' '.join(tests)}; "
                  f"pytest ended with {done.returncode}", flush=True)
            print("\n".join("    | " + out for out in done.stdout.splitlines()[-25:]), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""On the side branch only, never merged: the frame's own locks, which the breaking rule does not break. Each with
below is made a nullcontext in a copy of the tree, one at a time, and the named test runs on that copy; the outcome is
printed as pytest gives it."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FRAME = "bench/dodambench/frame.py"
CLOSES = "tests/test_frame_lines.py::test_two_closes_at_once_only_one_gets_past_the_check"
ORDER = "tests/test_frame_lines.py::test_no_sender_is_inside_its_send_when_the_program_is_marked_ended_or_reaped"
MARK = "tests/test_frame_lines.py::test_the_mark_waits_for_a_stop_between_its_term_and_the_record_of_its_deadline"
BREAKS = [
    (1353, "with self._entry:", "the entry of close", CLOSES),
    (1641, "with reaping:", "signal_group", ORDER),
    (1651, "with reaping:", "end_child", MARK),
    (1676, "with reaping:", "the mark in end_what_is_left", ORDER),
]


def main() -> int:
    for line, before, where, test in BREAKS:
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
            lines[line - 1] = text.replace(before, "with contextlib.nullcontext():")
            path.write_text("\n".join(lines), encoding="utf-8")
            env = {**os.environ, "PYTHONPYCACHEPREFIX": str(Path(tmp) / "pycache"), "PYTHONUNBUFFERED": "1"}
            done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rfEs", "-p", "no:cacheprovider",
                                   f"--basetemp={Path(tmp) / 'base'}", test], cwd=copy / "bench", env=env,
                                  capture_output=True, text=True, timeout=600)
            print(f"== frame.py:{line} ({where}): {before!r} -> 'with contextlib.nullcontext():'; {test}; "
                  f"pytest ended with {done.returncode}", flush=True)
            print("\n".join("    | " + out for out in done.stdout.splitlines()[-25:]), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

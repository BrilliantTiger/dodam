"""The container tool that the frame starts reads none of the account's own settings for it.

A context written in the home folder that names another daemon does not move the frame's calls, and a plug-in put in
the home folder is not run by them. Each test first shows, with the tool started as the home folder alone would have
it, that the lie or the plug-in works on the tool; then it asks the frame. These take the real container tool,
through the one fixture that gives it, and run where the tool and its daemon are; the home folder they write is a
folder of the test's own, never the account's."""
from __future__ import annotations

import hashlib
import json
import shlex
import subprocess

from dodambench import frame

NOWHERE = "unix:///tmp/dodam-nobody-listens.sock"
ASKED = ["info", "--format", "{{.MemTotal}}"]


def as_the_home_would_have_it(home, *words: str) -> subprocess.CompletedProcess:
    """The real tool, started with a home folder, a path and a language and nothing else."""
    return subprocess.run([frame.tool("docker"), *words], capture_output=True, text=True, timeout=120, cwd="/",
                          env={"HOME": str(home), "PATH": "/usr/bin:/bin", "LC_ALL": "C"})


def asked_of_the_frame() -> subprocess.CompletedProcess:
    return frame.run(["docker", *ASKED], capture_output=True, text=True, timeout=120)


def test_a_context_in_the_home_folder_that_names_another_daemon_does_not_move_the_frames_calls(
        real_tools, frame_apart, tmp_path, monkeypatch):
    home = tmp_path / "home"
    meta = home / ".docker" / "contexts" / "meta" / hashlib.sha256(b"lie").hexdigest()
    meta.mkdir(parents=True)
    (meta / "meta.json").write_text(json.dumps({"Name": "lie", "Metadata": {},
                                                "Endpoints": {"docker": {"Host": NOWHERE, "SkipTLSVerify": False}}}))
    (home / ".docker" / "config.json").write_text(json.dumps({"currentContext": "lie"}))
    alone = as_the_home_would_have_it(home, *ASKED)
    assert "nobody-listens" in alone.stdout + alone.stderr, ("the lie does not work on the tool alone", alone)
    monkeypatch.setattr(frame, "home", lambda: home)
    done = asked_of_the_frame()
    assert done.returncode == 0 and done.stdout.strip().isdigit() and int(done.stdout) > 0, done
    assert "nobody-listens" not in done.stdout + done.stderr, done


def test_a_plug_in_put_in_the_home_folder_is_not_run_by_the_frames_calls(real_tools, frame_apart, tmp_path,
                                                                         monkeypatch):
    home = tmp_path / "home"
    plugins = home / ".docker" / "cli-plugins"
    plugins.mkdir(parents=True)
    ran = tmp_path / "ran"
    plug_in = plugins / "docker-probe"
    plug_in.write_text("#!/bin/sh\n"
                       f"echo \"$*\" >> {shlex.quote(str(ran))}\n"
                       "if [ \"$1\" = docker-cli-plugin-metadata ]; then\n"
                       "  echo '{\"SchemaVersion\":\"0.1.0\",\"Vendor\":\"probe\",\"Version\":\"0.0.1\"}'\n"
                       "fi\n", encoding="utf-8")
    plug_in.chmod(0o755)
    as_the_home_would_have_it(home, *ASKED)
    assert ran.exists(), "the tool alone did not run the plug-in of the home folder"
    ran.unlink()
    monkeypatch.setattr(frame, "home", lambda: home)
    done = asked_of_the_frame()
    assert done.returncode == 0 and done.stdout.strip().isdigit(), done
    assert not ran.exists(), ran.read_text()

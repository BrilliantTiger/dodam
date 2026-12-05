"""Pilot runner: usage regulation, the harbor command, token safety and result recording.

None of these tests needs Docker, Harbor or a real token; the token below is a made-up string.
"""
import functools
import json
import os
import signal
import stat
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conftest import ROOM, note_room
from dodambench import frame, pilot
from dodambench.convert import to_harbor
from dodambench.task import load_task

TASKS = Path(__file__).resolve().parents[1] / "tasks"
FAKE_TOKEN = "sk-ant-oat01-FAKE0123456789abcdefghijklmnopqrstuvwxyzFAKE"
FAKE_HARBOR = Path("/opt/dodam-test/bin/harbor")  # never run: the tests' runners are fakes
NOW = 1_790_000_000.0


@pytest.fixture(autouse=True)
def _frame_apart(frame_apart, tmp_path_factory):
    """Harbor here is a stand-in: the pilot's batch of the frame keeps its lock in the test's own folder, and the
    frame's tools are stand-ins, so that what the batch asks at its end reaches a stand-in, never the real tool."""
    from dodambench import frame
    from frame_standins import Standins
    made = Standins(tmp_path_factory.mktemp("pilot-stand-ins"))
    before = frame.use_tools(**made.tools())
    yield frame_apart
    frame.use_tools(**before)


def event(window="five_hour", utilization=0.1, status="allowed", resets=NOW + 3600, **extra) -> dict:
    info = {"status": status, "resetsAt": resets, "rateLimitType": window, "utilization": utilization}
    info.update(extra)
    return {"type": "rate_limit_event", "rate_limit_info": info, "uuid": "u", "session_id": "s"}


def lines(*events) -> list[str]:
    return [json.dumps(e) if isinstance(e, dict) else e for e in events]


# --- parsing rate_limit_event lines -------------------------------------------------------------

def test_parse_keeps_only_rate_limit_events_and_their_raw_info():
    out = pilot.parse_rate_limit_events(lines(
        {"type": "system", "subtype": "init"},
        event("five_hour", 0.25),
        {"type": "assistant", "message": {}},
        event("seven_day", 0.4, status="allowed_warning"),
    ))
    assert [i["rateLimitType"] for i in out] == ["five_hour", "seven_day"]
    assert out[0]["utilization"] == 0.25
    assert out[1]["status"] == "allowed_warning"


def test_parse_skips_malformed_lines():
    out = pilot.parse_rate_limit_events(lines(
        "", "not json at all", "{broken", "[1, 2]", "null", '{"type": "rate_limit_event"}',
        '{"type": "rate_limit_event", "rate_limit_info": "oops"}',
        '{"type": "rate_limit_event", "rate_limit_info": {"status": 7}}',
        event("five_hour", 0.3),
    ))
    assert len(out) == 1 and out[0]["utilization"] == 0.3


def test_parse_accepts_carriage_returns_and_leading_noise():
    raw = "\x1b[0m" + json.dumps(event("five_hour", 0.2)) + "\r"
    assert len(pilot.parse_rate_limit_events([raw, json.dumps(event("five_hour", 0.2)) + "\r\n"])) == 2


def test_latest_windows_takes_the_last_event_of_each_window():
    windows = pilot.latest_windows(pilot.parse_rate_limit_events(lines(
        event("five_hour", 0.1), event("seven_day", 0.2), event("five_hour", 0.35))))
    assert windows["five_hour"]["utilization"] == 0.35
    assert windows["five_hour"]["utilization_pct"] == pytest.approx(35.0)
    assert windows["seven_day"]["utilization"] == 0.2
    assert windows["five_hour"]["resets_at"] == NOW + 3600
    assert windows["five_hour"]["status"] == "allowed"


def test_latest_windows_reads_the_unified_windows_block():
    info = event("five_hour", 0.1, unifiedWindows={
        "five_hour": {"utilization": 0.6, "resetsAt": 1, "status": "allowed_warning"},
        "seven_day": {"utilization": 0.3, "resetsAt": 2}})["rate_limit_info"]
    windows = pilot.latest_windows([info])
    assert windows["five_hour"]["utilization"] == 0.6 and windows["five_hour"]["status"] == "allowed_warning"
    assert windows["seven_day"]["utilization"] == 0.3 and windows["seven_day"]["resets_at"] == 2


def test_latest_windows_of_nothing_is_empty():
    assert pilot.latest_windows([]) == {}


def test_missing_utilization_stays_unknown():
    windows = pilot.latest_windows([{"status": "allowed", "rateLimitType": "five_hour"}])
    assert windows["five_hour"]["utilization"] is None
    assert windows["five_hour"]["utilization_pct"] is None


@pytest.mark.parametrize("raw,pct", [(0, 0.0), (0.5, 50.0), (0.99, 99.0), (1, 100.0), (1.0, 100.0), (1.2, 120.0),
                                     (37, 3700.0)])
def test_utilization_is_always_read_as_a_fraction(raw, pct):
    # Claude Code writes fractions (0.25 in the real run meant 25%); a value above 1 is past the limit,
    # never a small percent.
    assert pilot.normalize_percent(raw) == pytest.approx(pct)


def test_a_utilization_above_one_is_over_every_limit():
    assert not pilot.decide(win(1.2, 0.1), 100, 100, NOW).start
    assert not pilot.decide(win(0.1, 37), 100, 100, NOW).start


@pytest.mark.parametrize("raw", [None, "x", True, -1, float("nan")])
def test_utilization_that_makes_no_sense_is_unknown(raw):
    assert pilot.normalize_percent(raw) is None


def test_reset_times_in_milliseconds_are_read_as_seconds():
    assert pilot.epoch_seconds(1_790_000_000) == 1_790_000_000
    assert pilot.epoch_seconds(1_790_000_000_000) == 1_790_000_000
    assert pilot.epoch_seconds(None) is None


# --- the start / stop decision -------------------------------------------------------------------

def win(five=None, week=None, five_status="allowed", week_status="allowed", reset_five=NOW + 3600, reset_week=NOW + 86400):
    windows = {}
    if five is not None:
        windows["five_hour"] = {"utilization": five, "utilization_pct": pilot.normalize_percent(five),
                                "resets_at": reset_five, "status": five_status}
    if week is not None:
        windows["seven_day"] = {"utilization": week, "utilization_pct": pilot.normalize_percent(week),
                                "resets_at": reset_week, "status": week_status}
    return windows


def test_first_run_with_nothing_known_starts():
    assert pilot.decide({}, 50, 50, NOW).start


def test_below_both_thresholds_starts():
    assert pilot.decide(win(0.49, 0.49), 50, 50, NOW).start


def test_five_hour_at_the_threshold_stops_with_the_reset_time():
    d = pilot.decide(win(0.5, 0.1), 50, 50, NOW)
    assert not d.start and d.wait_until == NOW + 3600
    assert "five_hour" in d.reason and "50" in d.reason


def test_weekly_at_the_threshold_stops_with_the_weekly_reset_time():
    d = pilot.decide(win(0.1, 0.5), 50, 50, NOW)
    assert not d.start and d.wait_until == NOW + 86400
    assert "seven_day" in d.reason


def test_thresholds_are_options():
    assert pilot.decide(win(0.6, 0.1), 70, 50, NOW).start
    assert not pilot.decide(win(0.1, 0.6), 50, 40, NOW).start


def test_rejected_status_stops_even_below_the_thresholds():
    d = pilot.decide(win(0.1, 0.1, five_status="rejected"), 50, 50, NOW)
    assert not d.start and "rejected" in d.reason and d.wait_until == NOW + 3600


def test_other_weekly_windows_count_as_weekly():
    windows = win(0.1, 0.1)
    windows["seven_day_opus"] = {"utilization": 0.8, "utilization_pct": 80.0, "resets_at": NOW + 5, "status": "allowed"}
    assert not pilot.decide(windows, 50, 50, NOW).start


def test_a_window_that_has_already_reset_no_longer_counts():
    d = pilot.decide(win(0.9, 0.1, reset_five=NOW - 1), 50, 50, NOW)
    assert d.start


def test_using_extra_paid_usage_stops():
    windows = win(0.1, 0.1)
    windows["overage"] = {"utilization": None, "utilization_pct": None, "resets_at": NOW + 10,
                          "status": "allowed", "is_using_overage": True}
    d = pilot.decide(windows, 50, 50, NOW)
    assert not d.start and "extra" in d.reason


def test_unknown_reset_time_gives_no_wait_time():
    d = pilot.decide(win(0.9, 0.1, reset_five=None), 50, 50, NOW)
    assert not d.start and d.wait_until is None


# --- the token and the child environment -----------------------------------------------------------

def token_file(tmp_path: Path, text: str = FAKE_TOKEN + "\n", mode: int = 0o600) -> Path:
    path = tmp_path / "claude-token"
    path.write_text(text)
    path.chmod(mode)
    return path


def test_read_token_strips_the_newline(tmp_path):
    assert pilot.read_token(token_file(tmp_path)) == FAKE_TOKEN


@pytest.mark.parametrize("text", ["", "\n", "two\nlines\n", "has space\n"])
def test_read_token_refuses_files_that_are_not_one_bare_token(tmp_path, text):
    with pytest.raises(pilot.PilotError) as err:
        pilot.read_token(token_file(tmp_path, text))
    assert "two" not in str(err.value) and "space" not in str(err.value)


def test_read_token_refuses_a_file_others_can_read(tmp_path):
    with pytest.raises(pilot.PilotError) as err:
        pilot.read_token(token_file(tmp_path, mode=0o644))
    assert FAKE_TOKEN not in str(err.value)


def test_read_token_names_the_missing_file_without_a_token(tmp_path):
    with pytest.raises(pilot.PilotError):
        pilot.read_token(tmp_path / "nope")


def test_child_env_drops_the_settings_that_would_let_python_load_another_harbor():
    env = pilot.child_env({"PATH": "/bin", "PYTHONPATH": "/elsewhere", "PYTHONHOME": "/py", "PYTHONSTARTUP": "/s.py"},
                          FAKE_TOKEN)
    assert not [k for k in env if k.startswith("PYTHON")]
    assert env["PATH"] == "/bin"


def test_child_env_has_the_token_oauth_flag_and_no_api_key():
    base = {"PATH": "/bin", "HOME": "/h", "ANTHROPIC_API_KEY": "sk-ant-api-x", "ANTHROPIC_AUTH_TOKEN": "t",
            "ANTHROPIC_BASE_URL": "http://x", "CLAUDE_CODE_OAUTH_TOKEN": "old", "CLAUDE_CODE_USE_BEDROCK": "1",
            "OPENAI_API_KEY": "o"}
    env = pilot.child_env(base, FAKE_TOKEN)
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == FAKE_TOKEN
    assert env["CLAUDE_FORCE_OAUTH"] == "1"
    assert env["PATH"] == "/bin" and env["HOME"] == "/h"
    assert not [k for k in env if k.startswith("ANTHROPIC_")]
    assert "CLAUDE_CODE_USE_BEDROCK" not in env and "OPENAI_API_KEY" not in env
    assert base["ANTHROPIC_API_KEY"] == "sk-ant-api-x"  # the caller's environment is left alone


def test_harbor_command_never_carries_the_token_or_an_api_key(tmp_path):
    cmd = pilot.harbor_command(Path("/x/harbor"), tmp_path / "task", tmp_path / "jobs", "job1", "2.1.326", model=None)
    assert all(FAKE_TOKEN not in a for a in cmd)
    joined = " ".join(cmd)
    assert "OAUTH" not in joined and "API_KEY" not in joined and "--ae" not in cmd and "--ve" not in cmd
    assert cmd[0] == "/x/harbor" and cmd[1] == "run"
    assert cmd[cmd.index("-a") + 1] == "claude-code"
    assert "version=2.1.326" in cmd and cmd[cmd.index("version=2.1.326") - 1] == "--ak"
    assert "--bare" not in joined and "-m" not in cmd
    assert cmd[cmd.index("--job-name") + 1] == "job1"
    assert "--yes" in cmd


def test_harbor_command_lets_the_agent_reach_the_model_host(tmp_path):
    # With the subscription token Harbor cannot guess the agent's endpoint and adds no host to the
    # agent's network allowlist, so every request was dropped (ECONNRESET) until the host was named.
    cmd = pilot.harbor_command(Path("harbor"), tmp_path, tmp_path, "j", "2.1.326")
    assert cmd[cmd.index("--allow-agent-host") + 1] == "api.anthropic.com"
    cmd = pilot.harbor_command(Path("harbor"), tmp_path, tmp_path, "j", "2.1.326", allow_hosts=["a.example", "b.example"])
    hosts = [cmd[i + 1] for i, a in enumerate(cmd) if a == "--allow-agent-host"]
    assert hosts == ["a.example", "b.example"]
    assert "--allow-environment-host" not in cmd  # the verifier and the setup get no extra host


def test_harbor_command_passes_a_model_only_when_asked(tmp_path):
    cmd = pilot.harbor_command(Path("harbor"), tmp_path, tmp_path, "j", "2.1.326", model="claude-sonnet-5-5")
    assert cmd[cmd.index("-m") + 1] == "claude-sonnet-5-5"


def test_the_pinned_version_is_read_from_claude_version_output():
    assert pilot.parse_claude_version("2.1.326 (Claude Code)\n") == "2.1.326"
    with pytest.raises(pilot.PilotError):
        pilot.parse_claude_version("garbage")


# --- the leak scan ------------------------------------------------------------------------------------

def test_scan_finds_the_token_in_any_file_without_printing_it(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / "ok.txt").write_text("nothing here")
    (tmp_path / "a" / "b" / "claude-code.txt").write_text("log " + FAKE_TOKEN + " more")
    (tmp_path / "bin.dat").write_bytes(b"\x00\x01" + FAKE_TOKEN.encode() + b"\xff")
    hits = pilot.scan_for_token(tmp_path, FAKE_TOKEN)
    assert sorted(p.name for p in hits) == ["bin.dat", "claude-code.txt"]


def test_scan_of_a_clean_tree_finds_nothing_and_reads_the_whole_tree(tmp_path):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "f.json").write_text(json.dumps({"a": 1}))
    assert pilot.scan_for_token(tmp_path, FAKE_TOKEN) == []


def test_scan_finds_a_token_in_a_file_name(tmp_path):
    (tmp_path / (FAKE_TOKEN + ".txt")).write_text("x")
    assert pilot.scan_for_token(tmp_path, FAKE_TOKEN)


def test_scan_finds_a_token_split_across_the_read_chunks(tmp_path):
    (tmp_path / "big.log").write_bytes(b"a" * (pilot.SCAN_CHUNK - 10) + FAKE_TOKEN.encode() + b"b" * 100)
    assert pilot.scan_for_token(tmp_path, FAKE_TOKEN)


def test_a_token_in_a_name_is_masked_in_every_report(tmp_path):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / (FAKE_TOKEN + ".txt")).write_text("x")
    (tmp_path / ("dir-" + FAKE_TOKEN)).mkdir()
    scan = pilot.check_for_token(tmp_path, FAKE_TOKEN)
    assert not scan.clean
    assert sorted(scan.hits) == ["d/<token>.txt", "dir-<token>"]
    assert FAKE_TOKEN not in json.dumps(scan.as_dict())
    with pytest.raises(pilot.TokenLeak) as err:
        pilot.assert_no_leak(tmp_path, FAKE_TOKEN)
    assert FAKE_TOKEN not in str(err.value) and "<token>.txt" in str(err.value)


skip_as_root = pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads every file")


@skip_as_root
def test_a_file_the_scan_cannot_read_fails_the_scan(tmp_path):
    secret = tmp_path / "from-container.log"
    secret.write_text(FAKE_TOKEN)
    secret.chmod(0)
    try:
        scan = pilot.check_for_token(tmp_path, FAKE_TOKEN)
        assert not scan.clean and scan.hits == [] and scan.unchecked == ["from-container.log"]
        with pytest.raises(pilot.TokenLeak) as err:
            pilot.assert_no_leak(tmp_path, FAKE_TOKEN)
        assert "could not" in str(err.value) and FAKE_TOKEN not in str(err.value)
    finally:
        secret.chmod(0o600)


@skip_as_root
def test_a_folder_the_scan_cannot_open_fails_the_scan(tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "inside.log").write_text(FAKE_TOKEN)
    locked.chmod(0)
    try:
        scan = pilot.check_for_token(tmp_path, FAKE_TOKEN)
        assert not scan.clean and scan.unchecked == ["locked"]
    finally:
        locked.chmod(0o700)


def test_assert_no_leak_fails_loudly_without_the_token_in_the_message(tmp_path):
    (tmp_path / "x.log").write_text(FAKE_TOKEN)
    with pytest.raises(pilot.TokenLeak) as err:
        pilot.assert_no_leak(tmp_path, FAKE_TOKEN)
    assert FAKE_TOKEN not in str(err.value) and "x.log" in str(err.value)
    pilot.assert_no_leak(tmp_path / "missing-dir-is-fine", FAKE_TOKEN)


# --- the verifier never gets credentials -----------------------------------------------------------------

def test_a_converted_task_gives_the_verifier_no_environment(tmp_path):
    task_dir = to_harbor(load_task(TASKS / "web-signup"), "python", tmp_path, "dodam-bench/python:dev")
    assert pilot.verifier_env_problems(task_dir) == []


def test_verifier_env_problems_are_found_in_the_task_and_in_the_trial_config(tmp_path):
    task_dir = to_harbor(load_task(TASKS / "web-signup"), "python", tmp_path / "t", "dodam-bench/python:dev")
    toml = task_dir / "task.toml"
    toml.write_text(toml.read_text().replace(
        '[verifier]\n', '[verifier]\nenv = { CLAUDE_CODE_OAUTH_TOKEN = "${CLAUDE_CODE_OAUTH_TOKEN}" }\n'))
    assert pilot.verifier_env_problems(task_dir)
    clean = to_harbor(load_task(TASKS / "web-signup"), "python", tmp_path / "c", "dodam-bench/python:dev")
    job = tmp_path / "job" / "trial"
    job.mkdir(parents=True)
    (job / "config.json").write_text(json.dumps({"agent": {"env": {"A": "b"}}, "verifier": {"env": {"ANTHROPIC_API_KEY": "x"}}}))
    assert pilot.verifier_env_problems(clean, tmp_path / "job")
    (job / "config.json").write_text(json.dumps({"agent": {"env": {"A": "b"}}, "verifier": {"env": {}}}))
    assert pilot.verifier_env_problems(clean, tmp_path / "job") == []


@pytest.mark.parametrize("old,new", [('environment_mode = "separate"', 'environment_mode = "shared"'),
                                     ('network_mode = "no-network"', 'network_mode = "public"')])
def test_the_verifier_must_stay_separate_and_without_network(tmp_path, old, new):
    task_dir = to_harbor(load_task(TASKS / "web-signup"), "python", tmp_path, "dodam-bench/python:dev")
    toml = task_dir / "task.toml"
    head, verifier = toml.read_text().split("[verifier]\n", 1)
    assert old in verifier
    toml.write_text(head + "[verifier]\n" + verifier.replace(old, new, 1))
    problems = pilot.verifier_env_problems(task_dir)
    assert problems and any(new.split(" = ")[0] in p for p in problems)


# --- reading what the agent and Harbor wrote -----------------------------------------------------------------

def make_trial(job_dir: Path, rewards=(1.0, 0.5), tokens=(100, 20, 30), five_status="allowed",
               result_error=False, week=0.1) -> None:
    trial = job_dir / "web-signup__python__abc"
    result = {"task_name": "dodam/web-signup-python", "trial_name": trial.name,
              "agent_info": {"name": "claude-code", "version": "2.1.326", "model_info": None},
              "exception_info": None,
              "started_at": "2026-11-17T07:13:20Z", "finished_at": "2026-11-17T07:20:20Z",
              "verifier_result": {"rewards": {"reward": rewards[-1]}},
              "step_results": []}
    for name, reward in zip(("build", "change-1"), rewards):
        result["step_results"].append({
            "step_name": name,
            "agent_result": {"n_input_tokens": tokens[0], "n_cache_tokens": tokens[1], "n_output_tokens": tokens[2],
                             "cost_usd": 0.5},
            "verifier_result": {"rewards": {"reward": reward, "build_ok": 1.0, "functional_pass_rate": 1.0}},
            "exception_info": None,
            "agent_execution": {"started_at": "2026-11-17T07:13:20Z", "finished_at": "2026-11-17T07:15:20Z"},
            "verifier": {"started_at": "2026-11-17T07:15:20Z", "finished_at": "2026-11-17T07:16:20Z"}})
        agent = trial / "steps" / name / "agent"
        agent.mkdir(parents=True)
        (agent / "claude-code.txt").write_text("\n".join(lines(
            {"type": "system", "subtype": "init", "model": "claude-sonnet-5-5", "claude_code_version": "2.1.326"},
            event("five_hour", 0.3 if name == "build" else 0.4, status=five_status),
            event("seven_day", week),
            {"type": "result", "subtype": "success", "is_error": result_error, "total_cost_usd": 0.5, "num_turns": 7,
             "usage": {"input_tokens": 10, "output_tokens": 30, "cache_read_input_tokens": 20,
                       "cache_creation_input_tokens": 90}})) + "\n")
    (trial / "result.json").write_text(json.dumps(result))
    (job_dir / "result.json").write_text(json.dumps({"n_total_trials": 1, "stats": {}}))
    (trial / "config.json").write_text(json.dumps({"agent": {}, "verifier": {"env": {}}}))


def test_read_trial_gives_step_rewards_tokens_and_times(tmp_path):
    make_trial(tmp_path)
    trial = pilot.read_trial(tmp_path)
    assert [s["step"] for s in trial["steps"]] == ["build", "change-1"]
    assert [s["reward"] for s in trial["steps"]] == [1.0, 0.5]
    assert trial["steps"][0]["rewards"]["build_ok"] == 1.0
    assert trial["steps"][0]["agent_seconds"] == pytest.approx(120.0)
    assert trial["steps"][0]["verifier_seconds"] == pytest.approx(60.0)
    assert trial["steps"][0]["tokens"] == {"input": 100, "cache": 20, "output": 30, "cost_usd": 0.5}
    assert trial["error"] is None


def test_read_trial_reports_a_step_that_never_got_a_reward(tmp_path):
    make_trial(tmp_path)
    path = next(tmp_path.glob("*/result.json"))
    data = json.loads(path.read_text())
    data["step_results"][1]["verifier_result"] = None
    data["step_results"][1]["exception_info"] = {"exception_type": "AgentTimeoutError", "exception_message": "slow"}
    path.write_text(json.dumps(data))
    trial = pilot.read_trial(tmp_path)
    assert trial["steps"][1]["reward"] is None
    assert trial["steps"][1]["error"] == "AgentTimeoutError: slow"


def test_read_trial_without_any_trial_is_an_error(tmp_path):
    (tmp_path / "result.json").write_text("{}")
    with pytest.raises(pilot.PilotError):
        pilot.read_trial(tmp_path)


def test_read_agent_output_collects_events_model_version_and_usage(tmp_path):
    make_trial(tmp_path)
    out = pilot.read_agent_output(tmp_path)
    assert [i["rateLimitType"] for i in out["rate_limit_infos"]] == ["five_hour", "seven_day"] * 2
    assert out["model"] == "claude-sonnet-5-5"
    assert out["claude_code_version"] == "2.1.326"
    assert out["usage"] == {"input": 20, "cache_read": 40, "cache_creation": 180, "output": 60,
                            "cost_usd": 1.0, "num_turns": 14}


def test_read_agent_output_orders_steps_by_the_task_not_by_name(tmp_path):
    make_trial(tmp_path)
    out = pilot.read_agent_output(tmp_path, step_order=["build", "change-1"])
    assert out["rate_limit_infos"][-2]["utilization"] == 0.4  # change-1 came last


# --- one pilot run, with a fake Harbor ---------------------------------------------------------------------------

class FakeRunner:
    def __init__(self, leak=False, returncode=0, rewards=(1.0, 1.0), stray_leak=False, agent_error=False,
                 name_leak=False, unreadable=False, bad_time=False, interrupt=False, trial_error=False,
                 result_error=False, five_status="allowed", week=0.1, docker=None, containers=()):
        self.calls, self.leak, self.returncode, self.rewards = [], leak, returncode, rewards
        self.stray_leak, self.agent_error = stray_leak, agent_error
        self.name_leak, self.unreadable, self.bad_time, self.interrupt = name_leak, unreadable, bad_time, interrupt
        self.trial_error, self.result_error, self.five_status = trial_error, result_error, five_status
        self.timeouts, self.week, self.docker, self.containers = [], week, docker, list(containers)

    def __call__(self, cmd, env, log_path, timeout, on_start=None):
        self.calls.append((list(cmd), dict(env)))
        self.timeouts.append(timeout)
        jobs = Path(cmd[cmd.index("-o") + 1]) / cmd[cmd.index("--job-name") + 1]
        jobs.mkdir(parents=True)
        if self.docker is not None:
            self.docker.projects += self.containers
        make_trial(jobs, rewards=self.rewards, five_status=self.five_status, result_error=self.result_error,
                   week=self.week)
        token = env["CLAUDE_CODE_OAUTH_TOKEN"]
        path = next(jobs.glob("*/result.json"))
        data = json.loads(path.read_text())
        if self.bad_time:
            data["started_at"] = "not a time"
        if self.trial_error:
            data["exception_info"] = {"exception_type": "VerifierTimeoutError", "exception_message": "judge too slow"}
        path.write_text(json.dumps(data))
        if self.name_leak:
            (jobs / (token + ".txt")).write_text("x")
        if self.unreadable:
            locked = jobs / "from-container.log"
            locked.write_text(token)
            locked.chmod(0)
        if self.interrupt:
            if self.stray_leak:
                (Path(log_path).parents[1] / "stray.log").write_text(token)
            raise KeyboardInterrupt
        if self.agent_error:
            path = next(jobs.glob("*/result.json"))
            data = json.loads(path.read_text())
            for step in data["step_results"]:
                step["exception_info"] = {"exception_type": "UnknownApiError", "exception_message": "Command failed"}
            path.write_text(json.dumps(data))
        if self.leak:
            (jobs / "oops.log").write_text(env["CLAUDE_CODE_OAUTH_TOKEN"])
        if self.stray_leak:  # a file outside the run's own folder but inside the batch
            (Path(log_path).parents[1] / "stray.log").write_text(env["CLAUDE_CODE_OAUTH_TOKEN"])
        Path(log_path).write_text("harbor output\n")
        return self.returncode


class FakeDocker:
    """Containers of Harbor runs, by compose project name."""

    def __init__(self, leftovers=(), stuck=()):
        self.projects = list(leftovers)
        self.stuck = list(stuck)
        self.removed: list[str] = []

    def leftovers(self, prefix):
        return [p for p in self.projects if p.startswith(prefix)]

    def remove(self, prefix):
        gone = [p for p in self.projects if p.startswith(prefix) and p not in self.stuck]
        self.removed += gone
        self.projects = [p for p in self.projects if p not in gone]
        return self.leftovers(prefix)


def pilot_args(tmp_path, **kw):
    args = dict(task_path=TASKS / "web-signup", languages=["python"], out_root=tmp_path / "out",
                token_file=token_file(tmp_path), harbor=FAKE_HARBOR, claude_version="2.1.326",
                max_five_hour=50.0, max_weekly=50.0, wait_for_reset=False, model=None,
                base_env={"PATH": "/bin", "ANTHROPIC_API_KEY": "sk-ant-api-x"},
                now=lambda: NOW, timestamp="20261117T070000Z", image_check=lambda image: None,
                docker=FakeDocker(), harbor_check=lambda harbor: None, process_sampler=clean_table,
                process_interval=0.01)
    args.update(kw)
    return args


def clean_table() -> bytes:
    return b"    1 /sbin/launchd\n  202 harbor run -p task\n"


def test_a_run_writes_one_record_and_a_summary(tmp_path):
    runner = FakeRunner()
    summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path))
    root = tmp_path / "out" / "20261117T070000Z"
    record = json.loads((root / "python" / "record.json").read_text())
    assert record["language"] == "python" and record["task"] == "web-signup"
    assert [(s["step"], s["reward"]) for s in record["steps"]] == [("build", 1.0), ("change-1", 1.0)]
    assert record["reward"] == 1.0
    assert record["wall_seconds"] >= 0
    assert record["claude_code_version"]["pinned"] == "2.1.326"
    assert record["claude_code_version"]["observed"] == "2.1.326"
    assert record["model"] == "claude-sonnet-5-5"
    assert record["usage"]["output"] == 60
    assert record["rate_limits"]["before"] == {}
    assert record["rate_limits"]["after"]["five_hour"]["utilization"] == 0.4
    assert record["rate_limits"]["after"]["seven_day"]["utilization"] == 0.1
    assert len(record["rate_limits"]["events"]) == 4
    assert record["leak_scan"] == {"clean": True, "hits": [], "unchecked": []}
    assert record["verifier_env_problems"] == []
    assert Path(record["harbor_job"]).is_dir()
    assert record["status"] == "ok"
    assert summary["runs"][0]["language"] == "python"
    assert json.loads((root / "summary.json").read_text())["runs"][0]["reward"] == 1.0


def test_the_child_environment_of_a_run_has_the_token_and_no_api_key(tmp_path):
    runner = FakeRunner()
    pilot.run_pilot(runner=runner, **pilot_args(tmp_path))
    cmd, env = runner.calls[0]
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == FAKE_TOKEN and env["CLAUDE_FORCE_OAUTH"] == "1"
    assert "ANTHROPIC_API_KEY" not in env
    assert all(FAKE_TOKEN not in a for a in cmd)


def test_the_token_is_not_in_any_file_the_runner_writes(tmp_path):
    pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path))
    assert pilot.scan_for_token(tmp_path / "out", FAKE_TOKEN) == []


def test_a_leak_is_reported_loudly_and_recorded_without_the_token(tmp_path):
    with pytest.raises(pilot.TokenLeak) as err:
        pilot.run_pilot(runner=FakeRunner(leak=True), **pilot_args(tmp_path))
    assert FAKE_TOKEN not in str(err.value) and "oops.log" in str(err.value)
    record = json.loads((tmp_path / "out" / "20261117T070000Z" / "python" / "record.json").read_text())
    assert record["leak_scan"]["clean"] is False and record["status"] == "token-leak"
    assert pilot.scan_for_token(tmp_path / "out" / "20261117T070000Z" / "python" / "record.json", FAKE_TOKEN) == []


def test_the_whole_batch_is_scanned_after_the_records_are_written(tmp_path):
    with pytest.raises(pilot.TokenLeak) as err:
        pilot.run_pilot(runner=FakeRunner(stray_leak=True), **pilot_args(tmp_path))
    assert FAKE_TOKEN not in str(err.value) and "stray.log" in str(err.value)


def test_a_step_the_agent_failed_is_not_recorded_as_ok(tmp_path):
    # Harbor still judges the step and gives a reward when the agent's command failed (an API error),
    # so a reward alone does not mean the agent ran.
    summary = pilot.run_pilot(runner=FakeRunner(agent_error=True), **pilot_args(tmp_path))
    run = summary["runs"][0]
    assert run["status"] == "agent-error"
    record = json.loads((tmp_path / "out" / "20261117T070000Z" / "python" / "record.json").read_text())
    assert record["steps"][0]["error"] == "UnknownApiError: Command failed"


def test_the_record_keeps_the_values_seen_at_the_start_of_the_run(tmp_path):
    # Nothing is known before the very first run, so the first event of the run stands for the start.
    pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path))
    record = json.loads((tmp_path / "out" / "20261117T070000Z" / "python" / "record.json").read_text())
    assert record["rate_limits"]["first"]["five_hour"]["utilization"] == 0.3
    assert record["rate_limits"]["after"]["five_hour"]["utilization"] == 0.4
    summary = json.loads((tmp_path / "out" / "20261117T070000Z" / "summary.json").read_text())
    assert summary["runs"][0]["rate_limits"]["first"]["five_hour"]["utilization"] == 0.3


def test_the_first_values_of_each_window_come_from_its_first_event():
    first = pilot.first_windows(pilot.parse_rate_limit_events(lines(
        event("five_hour", 0.1), event("seven_day", 0.2), event("five_hour", 0.35))))
    assert first["five_hour"]["utilization"] == 0.1 and first["seven_day"]["utilization"] == 0.2


# The shape Claude Code 2.1.326 wrote in the first real run: the representative window has no utilization
# of its own; the value is in unifiedWindows, as a fraction, with the reset time in epoch seconds.
REAL_INFO = {"status": "allowed", "resetsAt": 1795136400, "rateLimitType": "seven_day", "overageStatus": "rejected",
             "overageDisabledReason": "org_level_disabled", "isUsingOverage": False,
             "unifiedWindows": {"seven_day": {"utilization": 0.25, "resetsAt": 1795136400, "status": "allowed"}}}


def real_event(utilization):
    info = json.loads(json.dumps(REAL_INFO))
    info["unifiedWindows"]["seven_day"]["utilization"] = utilization
    return {"type": "rate_limit_event", "rate_limit_info": info, "uuid": "u", "session_id": "s"}


def test_the_first_values_take_the_whole_first_event_as_claude_code_writes_it():
    infos = pilot.parse_rate_limit_events(lines(real_event(0.25), real_event(0.3)))
    assert pilot.first_windows(infos)["seven_day"]["utilization"] == 0.25
    latest = pilot.latest_windows(infos)
    assert latest["seven_day"]["utilization"] == 0.3 and latest["seven_day"]["resets_at"] == 1795136400
    assert not pilot.decide(latest, 50, 30, 1795136400 - 10).start
    assert pilot.decide(latest, 50, 50, 1795136400 - 10).start


def test_regulated_windows_the_agent_never_reported_are_named():
    infos = pilot.parse_rate_limit_events(lines(real_event(0.25)))
    assert pilot.unreported_windows(pilot.latest_windows(infos)) == ["five_hour"]
    assert pilot.unreported_windows({}) == ["five_hour", "seven_day"]
    assert pilot.unreported_windows(win(0.1, 0.1)) == []


def test_the_record_names_the_windows_the_agent_never_reported(tmp_path):
    pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path))
    record = json.loads((tmp_path / "out" / "20261117T070000Z" / "python" / "record.json").read_text())
    assert record["rate_limits"]["unreported"] == []


def test_the_stop_message_says_when_the_window_resets(tmp_path):
    state = tmp_path / "out" / "state.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"windows": win(0.55, 0.1)}))
    summary = pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path))
    reason = summary["runs"][0]["reason"]
    assert "2026-09-21T15:13:20Z" in reason  # NOW + 3600 in UTC
    assert "--wait-for-reset" in reason


def test_a_failed_harbor_command_is_recorded_as_failed(tmp_path):
    summary = pilot.run_pilot(runner=FakeRunner(returncode=1), **pilot_args(tmp_path))
    assert summary["runs"][0]["status"] == "harbor-failed"


def test_a_run_over_the_threshold_does_not_start(tmp_path):
    runner = FakeRunner()
    state = tmp_path / "out" / "state.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"windows": win(0.55, 0.1)}))
    summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path))
    assert runner.calls == []
    assert summary["runs"][0]["status"] == "not-started"
    assert "five_hour" in summary["runs"][0]["reason"]
    assert summary["runs"][0]["rate_limits"]["before"]["five_hour"]["utilization"] == 0.55


def test_the_last_values_of_one_run_are_the_before_values_of_the_next(tmp_path):
    runner = FakeRunner()
    pilot.run_pilot(runner=runner, **pilot_args(tmp_path))
    state = json.loads((tmp_path / "out" / "state.json").read_text())
    assert state["windows"]["five_hour"]["utilization"] == 0.4
    again = pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, timestamp="20261117T080000Z"))
    assert again["runs"][0]["rate_limits"]["before"]["five_hour"]["utilization"] == 0.4


def test_languages_run_one_after_the_other(tmp_path):
    runner = FakeRunner()
    args = pilot_args(tmp_path, languages=["python", "go"])
    summary = pilot.run_pilot(runner=runner, **args)
    # make_trial writes five_hour 0.4 and weekly 0.1: below the thresholds, so both languages start
    assert [r["language"] for r in summary["runs"]] == ["python", "go"]
    assert len(runner.calls) == 2


def test_the_batch_stops_when_a_run_leaves_the_account_over_a_threshold(tmp_path):
    runner = FakeRunner()
    summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path, languages=["python", "go"], max_five_hour=40.0))
    assert [r["status"] for r in summary["runs"]] == ["ok", "not-started"]
    assert len(runner.calls) == 1


def test_a_language_the_task_does_not_cover_is_refused_before_anything_runs(tmp_path):
    runner = FakeRunner()
    with pytest.raises(pilot.PilotError):
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, languages=["cobol"]))
    assert runner.calls == []


def test_the_token_file_must_exist_before_anything_runs(tmp_path):
    runner = FakeRunner()
    with pytest.raises(pilot.PilotError):
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, token_file=tmp_path / "missing"))
    assert runner.calls == []


def test_waiting_for_the_reset_sleeps_until_then_and_starts(tmp_path):
    runner = FakeRunner()
    slept = []
    clock = {"t": NOW}

    def sleep(seconds):
        slept.append(seconds)
        clock["t"] += seconds

    state = tmp_path / "out" / "state.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"windows": win(0.9, 0.1, reset_five=NOW + 600)}))
    summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path, wait_for_reset=True, sleep=sleep,
                                                          now=lambda: clock["t"]))
    assert summary["runs"][0]["status"] == "ok"
    assert len(slept) == 1 and 600 <= slept[0] <= 700


# --- the leak scans hold on every path out of a run --------------------------------------------------------------

def read_record(tmp_path, lang="python"):
    return json.loads((tmp_path / "out" / "20261117T070000Z" / lang / "record.json").read_text())


def test_a_token_in_a_harbor_file_name_never_reaches_a_record_or_a_message(tmp_path):
    with pytest.raises(pilot.TokenLeak) as err:
        pilot.run_pilot(runner=FakeRunner(name_leak=True), **pilot_args(tmp_path))
    assert FAKE_TOKEN not in str(err.value) and "<token>.txt" in str(err.value)
    record_path = tmp_path / "out" / "20261117T070000Z" / "python" / "record.json"
    assert FAKE_TOKEN not in record_path.read_text() and "<token>.txt" in record_path.read_text()
    assert read_record(tmp_path)["status"] == "token-leak"
    for path in (tmp_path / "out").rglob("*"):
        if path.is_file() and FAKE_TOKEN not in path.name:
            assert FAKE_TOKEN.encode() not in path.read_bytes(), path.name


@skip_as_root
def test_an_unreadable_file_in_harbors_output_fails_the_run(tmp_path):
    with pytest.raises(pilot.TokenLeak) as err:
        pilot.run_pilot(runner=FakeRunner(unreadable=True), **pilot_args(tmp_path))
    assert "could not" in str(err.value)
    record = read_record(tmp_path)
    assert record["status"] == "leak-scan-failed"
    assert [u.rsplit("/", 1)[-1] for u in record["leak_scan"]["unchecked"]] == ["from-container.log"]


def test_a_leak_is_raised_even_when_harbors_output_cannot_be_read(tmp_path):
    with pytest.raises(pilot.TokenLeak):
        pilot.run_pilot(runner=FakeRunner(leak=True, bad_time=True), **pilot_args(tmp_path))
    assert read_record(tmp_path)["status"] == "token-leak"


def test_harbor_output_that_cannot_be_read_is_recorded_not_raised(tmp_path):
    summary = pilot.run_pilot(runner=FakeRunner(bad_time=True), **pilot_args(tmp_path))
    assert summary["runs"][0]["status"] == "no-result"
    assert "ValueError" in read_record(tmp_path)["error"]


def test_an_interrupted_run_still_gets_the_batch_scan(tmp_path):
    with pytest.raises(pilot.TokenLeak) as err:
        pilot.run_pilot(runner=FakeRunner(interrupt=True, stray_leak=True), **pilot_args(tmp_path))
    assert "stray.log" in str(err.value)


def test_an_interrupted_run_stops_its_containers_and_passes_the_interrupt_on(tmp_path):
    docker = FakeDocker()
    runner = FakeRunner(interrupt=True, docker=docker, containers=["web-signup__python__abc__env"])
    with pytest.raises(KeyboardInterrupt):
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, docker=docker, languages=["python", "go"]))
    assert docker.removed == ["web-signup__python__abc__env"]
    assert read_record(tmp_path)["status"] == "interrupted"
    summary = json.loads((tmp_path / "out" / "20261117T070000Z" / "summary.json").read_text())
    assert [r["language"] for r in summary["runs"]] == ["python"]
    assert len(runner.calls) == 1


# --- time limits and Harbor's containers -------------------------------------------------------------------------------

def test_a_timeout_stops_the_containers_and_the_batch(tmp_path):
    docker = FakeDocker()
    projects = ["web-signup__python__abc__env", "web-signup__python__abc__verifier-build"]
    runner = FakeRunner(returncode=pilot.TIMEOUT_RETURNCODE, docker=docker, containers=projects)
    summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path, docker=docker, languages=["python", "go"]))
    assert [r["status"] for r in summary["runs"]] == ["timeout", "not-started"]
    assert "time limit" in summary["runs"][1]["reason"]
    assert sorted(docker.removed) == sorted(projects)
    assert len(runner.calls) == 1


def test_containers_that_will_not_stop_hold_the_batch(tmp_path):
    docker = FakeDocker(stuck=["web-signup__python__abc__env"])
    runner = FakeRunner(returncode=pilot.TIMEOUT_RETURNCODE, docker=docker, containers=["web-signup__python__abc__env"])
    with pytest.raises(pilot.PilotError) as err:
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, docker=docker, languages=["python", "go"]))
    assert "web-signup__python__abc__env" in str(err.value)
    assert len(runner.calls) == 1
    assert read_record(tmp_path)["containers_left"] == ["web-signup__python__abc__env"]


def test_leftover_containers_of_an_earlier_run_keep_a_language_from_starting(tmp_path):
    runner = FakeRunner()
    docker = FakeDocker(leftovers=["web-signup__python__old__env"])
    summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path, docker=docker))
    assert runner.calls == [] and summary["runs"][0]["status"] == "not-started"
    assert "web-signup__python__old__env" in summary["runs"][0]["reason"]


def test_the_default_time_limit_is_above_harbors_own_limits(tmp_path):
    task = load_task(TASKS / "web-signup")
    harbor_own = sum(task.limits["agent_timeout_sec"] + task.limits["verifier_timeout_sec"] for _ in task.steps)
    assert pilot.harbor_time_limit(task) > harbor_own
    runner = FakeRunner()
    pilot.run_pilot(runner=runner, **pilot_args(tmp_path))
    assert runner.timeouts == [pilot.harbor_time_limit(task)]


HARBOR_STAND_IN = """
import signal, subprocess, sys, time
out, mode = sys.argv[1], sys.argv[2]
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
open(out + "/child.pid", "w").write(str(child.pid))
if mode == "exit":
    sys.exit(0)  # exits on its own and leaves its child running
if mode == "polite":
    def stop(*_):
        open(out + "/stopped-politely", "w").write("1")
        sys.exit(0)
    signal.signal(signal.SIGINT, stop)
else:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
open(out + "/ready", "w").write("1")
time.sleep(120)
"""


def gone(pid: int, within: float = 10.0) -> bool:
    end = time.monotonic() + within
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            note_room("seconds until the process was gone", time.monotonic() - (end - within), f"< {within:g}")
            return True
        time.sleep(0.05)
    return False


def start_stand_in(tmp_path, mode):
    script = tmp_path / "stand_in.py"
    script.write_text(HARBOR_STAND_IN)
    return [sys.executable, str(script), str(tmp_path), mode]


def wait_ready(tmp_path, within=10.0):
    end = time.monotonic() + within
    while not (tmp_path / "ready").exists() and time.monotonic() < end:
        time.sleep(0.05)
    if (tmp_path / "ready").exists():
        note_room("seconds until the stand-in was ready", time.monotonic() - (end - within), f"< {within:g}")


def test_a_timeout_asks_harbor_to_stop_and_ends_its_whole_process_group(tmp_path):
    started, timeout = time.monotonic(), 2.0
    code = pilot.run_subprocess(start_stand_in(tmp_path, "polite"), dict(os.environ), tmp_path / "h.log", timeout,
                                grace=10.0, term_grace=2.0)
    assert code == pilot.TIMEOUT_RETURNCODE
    assert (tmp_path / "stopped-politely").exists()  # Harbor gets the chance to clean up first
    assert gone(int((tmp_path / "child.pid").read_text()))
    # the runner's timer ran out: where an idle machine stands
    note_room("seconds", time.monotonic() - started, "< 20", start=timeout)
    assert time.monotonic() - started < 20
    assert "time limit" in (tmp_path / "h.log").read_text()


def test_a_harbor_that_ignores_the_stop_is_killed_with_its_group(tmp_path):
    started, timeout, grace, term_grace = time.monotonic(), 2.0, 1.0, 1.0
    code = pilot.run_subprocess(start_stand_in(tmp_path, "stubborn"), dict(os.environ), tmp_path / "h.log", timeout,
                                grace=grace, term_grace=term_grace)
    assert code == pilot.TIMEOUT_RETURNCODE
    assert gone(int((tmp_path / "child.pid").read_text()))
    # the runner's timer and the two waits it gives a Harbor that ignores the stop ran out: where an idle machine stands
    note_room("seconds", time.monotonic() - started, "< 20", start=timeout + grace + term_grace)
    assert time.monotonic() - started < 20


def test_ctrl_c_is_passed_to_harbor_and_its_group_is_ended(tmp_path):
    def interrupt(*_):
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGALRM, interrupt)
    try:
        cmd = start_stand_in(tmp_path, "polite")
        signal.setitimer(signal.ITIMER_REAL, 2.0)
        with pytest.raises(KeyboardInterrupt):
            pilot.run_subprocess(cmd, dict(os.environ), tmp_path / "h.log", 60.0, grace=10.0, term_grace=2.0)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    assert (tmp_path / "stopped-politely").exists()
    assert gone(int((tmp_path / "child.pid").read_text()))


# --- usage regulation, end to end -----------------------------------------------------------------------------------

def test_a_rejected_window_in_a_run_keeps_the_next_language_from_starting(tmp_path):
    runner = FakeRunner(five_status="rejected")
    summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path, languages=["python", "go"]))
    assert [r["status"] for r in summary["runs"]] == ["ok", "not-started"]
    assert "rejected" in summary["runs"][1]["reason"] and len(runner.calls) == 1


def test_a_utilization_above_one_in_a_run_keeps_the_next_language_from_starting(tmp_path):
    runner = FakeRunner(week=1.2)
    summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path, languages=["python", "go"], max_weekly=100.0))
    assert [r["status"] for r in summary["runs"]] == ["ok", "not-started"]
    assert "120%" in summary["runs"][1]["reason"]


@pytest.mark.parametrize("kw", [{"max_five_hour": 0}, {"max_weekly": 101}, {"max_agent_minutes_per_5h": 0}])
def test_limits_outside_their_range_are_refused_before_anything_runs(tmp_path, kw):
    runner = FakeRunner()
    with pytest.raises(pilot.PilotError):
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, **kw))
    assert runner.calls == []


def test_the_five_hour_guard_counts_this_runners_agent_minutes_of_the_last_five_hours():
    runs = [{"started_at": NOW - 7 * 3600, "ended_at": NOW - 5 * 3600 - 60, "agent_seconds": 5000},  # ended outside
            {"started_at": NOW - 3600, "ended_at": NOW - 2100, "agent_seconds": 1500}]
    assert pilot.guard_decision(runs, 30, NOW).start  # 25 minutes
    runs.append({"started_at": NOW - 600, "ended_at": NOW - 200, "agent_seconds": 400})
    d = pilot.guard_decision(runs, 30, NOW)  # 31.7 minutes
    assert not d.start and d.wait_until == NOW - 2100 + 5 * 3600  # when the older run's end leaves the window
    assert "guard" in d.reason and "not a measurement" in d.reason


def test_the_guard_counts_a_run_until_its_end_leaves_the_window():
    # started 5 h 1 min ago, its agent worked 120 minutes, it ended 3 hours ago: that work is recent
    runs = [{"started_at": NOW - 5 * 3600 - 60, "ended_at": NOW - 3 * 3600, "agent_seconds": 7200}]
    assert pilot.agent_minutes(runs, NOW) == pytest.approx(120)
    d = pilot.guard_decision(runs, 30, NOW)
    assert not d.start and d.wait_until == NOW - 3 * 3600 + 5 * 3600


def test_a_run_without_an_end_time_counts_and_gives_no_wait_time():
    runs = [{"started_at": NOW - 6 * 3600, "agent_seconds": 600}]
    d = pilot.guard_decision(runs, 5, NOW)
    assert not d.start and d.wait_until is None


def test_a_run_cut_short_counts_its_whole_wall_time_for_the_guard():
    # a step without an agent time was cut short; its agent may have worked for most of the run
    cut = [{"agent_seconds": 60.0}, {"agent_seconds": None}]
    assert pilot._run_agent_seconds({"status": "timeout", "wall_seconds": 3000.0, "steps": cut}) == 3000.0
    assert pilot._run_agent_seconds({"status": "ok", "wall_seconds": 3000.0, "steps": cut}) == 3000.0
    whole = [{"agent_seconds": 60.0}, {"agent_seconds": 90.0}]
    assert pilot._run_agent_seconds({"status": "agent-error", "wall_seconds": 3000.0, "steps": whole}) == 3000.0
    assert pilot._run_agent_seconds({"status": "ok", "wall_seconds": 3000.0, "steps": whole}) == 150.0


def test_a_run_adds_its_agent_time_to_the_guard_and_the_record_says_it_is_a_guard(tmp_path):
    pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path))
    guard_state = json.loads((tmp_path / "pilot-guard.json").read_text())  # beside the token file
    assert guard_state["version"] == 1
    [run] = guard_state["runs"]
    assert {k: run[k] for k in ("batch", "language", "started_at", "ended_at", "agent_seconds")} == {
        "batch": "20261117T070000Z", "language": "python", "started_at": NOW, "ended_at": NOW, "agent_seconds": 240.0}
    assert run["max_seconds"] >= pilot.harbor_time_limit(load_task(TASKS / "web-signup"))
    guard = read_record(tmp_path)["five_hour_guard"]
    assert guard["limit_minutes"] == 30 and guard["minutes_before"] == 0 and guard["minutes_after"] == 4
    assert "not a measurement" in guard["note"]


def test_the_guard_stops_the_batch_when_this_runners_agent_time_reaches_it(tmp_path):
    runner = FakeRunner()
    summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path, languages=["python", "go"],
                                                          max_agent_minutes_per_5h=3))
    assert [r["status"] for r in summary["runs"]] == ["ok", "not-started"]
    assert "guard" in summary["runs"][1]["reason"] and len(runner.calls) == 1


def test_waiting_for_the_guard_waits_until_old_runs_leave_the_window(tmp_path):
    slept = []
    clock = {"t": NOW}

    def sleep(seconds):
        slept.append(seconds)
        clock["t"] += seconds

    runs = [{"batch": "b", "language": "go", "started_at": NOW - 5 * 3600 - 1300, "ended_at": NOW - 5 * 3600 + 600,
             "agent_seconds": 1900}]
    state = tmp_path / "out" / "state.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"windows": {}, "runs": runs}))
    (tmp_path / "pilot-guard.json").write_text(json.dumps({"version": 1, "runs": [
        {"id": "old", "pid": 1, "max_seconds": 10800.0, **r} for r in runs]}))
    summary = pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, wait_for_reset=True, sleep=sleep,
                                                                now=lambda: clock["t"]))
    assert summary["runs"][0]["status"] == "ok"
    assert len(slept) == 1 and 600 <= slept[0] <= 700


# --- naming what went wrong -----------------------------------------------------------------------------------------

def test_an_error_outside_the_agent_is_a_trial_error(tmp_path):
    summary = pilot.run_pilot(runner=FakeRunner(trial_error=True), **pilot_args(tmp_path))
    assert summary["runs"][0]["status"] == "trial-error"


def test_the_agents_own_error_line_makes_an_agent_error(tmp_path):
    summary = pilot.run_pilot(runner=FakeRunner(result_error=True), **pilot_args(tmp_path))
    assert summary["runs"][0]["status"] == "agent-error"

# --- the pinned, patched Harbor ---------------------------------------------------------------------------------

def test_harbor_is_checked_before_the_token_is_read(tmp_path):
    runner = FakeRunner()

    def refuse(harbor):
        raise pilot.PilotError("refusing to use the token: Harbor in /v is not patched")

    with pytest.raises(pilot.PilotError) as err:
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, harbor_check=refuse, token_file=tmp_path / "missing"))
    assert "not patched" in str(err.value)
    assert runner.calls == []


def test_harbor_is_checked_again_right_before_each_run(tmp_path):
    seen = []
    pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, languages=["python", "go"],
                                                      harbor_check=lambda harbor: seen.append(harbor)))
    assert seen == [FAKE_HARBOR] * 3


def test_the_default_harbor_check_refuses_an_install_that_is_not_the_pinned_patched_one(tmp_path):
    with pytest.raises(pilot.PilotError) as err:
        pilot.check_harbor(tmp_path / "missing" / "harbor")
    assert "refusing" in str(err.value)


# --- the process table while Harbor runs ---------------------------------------------------------------------------

class Tables:
    """Clean process tables until call number `hit_from`, then one with the token in a command line."""

    def __init__(self, hit_from=None, error=None):
        self.calls, self.hit_from, self.error = 0, hit_from, error

    def __call__(self) -> bytes:
        self.calls += 1
        if self.error:
            raise self.error
        if self.hit_from is not None and self.calls >= self.hit_from:
            return clean_table() + f"  303 docker compose exec -e CLAUDE_CODE_OAUTH_TOKEN={FAKE_TOKEN} main\n".encode()
        return clean_table()


def test_a_run_records_its_process_table_samples(tmp_path):
    summary = pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path))
    record = json.loads((tmp_path / "out" / "20261117T070000Z" / "python" / "record.json").read_text())
    watch = record["process_watch"]
    assert watch["samples"] >= 2 and watch["hit_samples"] == 0 and watch["clean"] and watch["error"] is None
    assert isinstance(watch["agent_phase_samples"], int)
    assert record["status"] == "ok"
    assert summary["runs"][0]["process_watch"]["samples"] == watch["samples"]


def test_the_token_in_a_command_line_stops_the_batch_without_showing_the_token(tmp_path):
    with pytest.raises(pilot.TokenLeak) as err:
        pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, languages=["python", "go"],
                                                          process_sampler=Tables(hit_from=2)))
    assert FAKE_TOKEN not in str(err.value) and "303" in str(err.value)
    record = json.loads((tmp_path / "out" / "20261117T070000Z" / "python" / "record.json").read_text())
    assert record["status"] == "token-in-process-table"
    assert record["process_watch"]["hit_pids"] == [303]
    assert not (tmp_path / "out" / "20261117T070000Z" / "go").exists()
    assert pilot.scan_for_token(tmp_path / "out", FAKE_TOKEN) == []


def test_the_token_seen_before_harbor_starts_means_harbor_never_starts(tmp_path):
    runner = FakeRunner()
    with pytest.raises(pilot.TokenLeak):
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, process_sampler=Tables(hit_from=1)))
    assert runner.calls == []
    record = json.loads((tmp_path / "out" / "20261117T070000Z" / "python" / "record.json").read_text())
    assert record["status"] == "token-in-process-table" and record["harbor_returncode"] is None


def test_a_process_table_that_cannot_be_read_stops_the_batch(tmp_path):
    runner = FakeRunner()
    with pytest.raises(pilot.PilotError) as err:
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, process_sampler=Tables(error=OSError("no ps"))))
    assert not isinstance(err.value, pilot.TokenLeak) and "process-table" in str(err.value)
    assert runner.calls == []
    record = json.loads((tmp_path / "out" / "20261117T070000Z" / "python" / "record.json").read_text())
    assert record["status"] == "process-watch-failed"


def test_the_agent_phase_of_each_step_is_read_from_the_trial(tmp_path):
    make_trial(tmp_path)
    start = datetime(2026, 11, 17, 7, 13, 20, tzinfo=timezone.utc).timestamp()
    assert pilot.agent_windows(tmp_path) == [(start, start + 120.0), (start, start + 120.0)]
    assert pilot.agent_windows(tmp_path / "nothing-here") == []


# --- the watch stops a real Harbor even when ps cannot run -------------------------------------------------------------
# A stand-in Harbor in its own process group with one child, run by the real runner; ps is made to fail for the
# stopping side, and the readings come from a fake table that turns bad once the stand-in is up.

WATCHED_HARBOR = """#!{python}
import signal, subprocess, sys, time
out = {out!r}
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
open(out + "/child.pid", "w").write(str(child.pid))
def stop(*_):
    open(out + "/stopped-politely", "w").write("1")
    sys.exit(0)
signal.signal(signal.SIGINT, stop)
open(out + "/ready", "w").write("1")
time.sleep(30)
"""


def watched_harbor(tmp_path) -> Path:
    path = tmp_path / "bin" / "harbor"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(WATCHED_HARBOR.format(python=sys.executable, out=str(tmp_path)))
    path.chmod(0o755)
    return path


class ReadyTables:
    """Clean tables until the stand-in is up; then a table with the token, or a reading that fails."""

    def __init__(self, tmp_path, then):
        self.ready, self.then = tmp_path / "ready", then

    def __call__(self) -> bytes:
        if not self.ready.exists():
            return clean_table()
        if self.then == "error":
            raise BlockingIOError(11, "Resource temporarily unavailable")
        return clean_table() + f"  303 docker compose exec -e CLAUDE_CODE_OAUTH_TOKEN={FAKE_TOKEN} main\n".encode()


def break_ps(monkeypatch, how):
    """Make every `ps` this process starts fail: it cannot be started, or it exits with status 1. One reading is
    left as it is: the frame's reading of the start of its batch's own process (this process), which it makes when
    the batch opens, before Harbor starts; a batch that cannot make it does not open, which the frame's own tests
    show."""
    real = subprocess.run

    def run(args, *a, **kw):
        if args and str(args[0]).rsplit("/", 1)[-1] == "ps" and \
                list(args[1:]) != ["-o", "lstart=", "-p", str(os.getpid())]:
            if how == "cannot-start":
                raise BlockingIOError(11, "Resource temporarily unavailable")
            return subprocess.CompletedProcess(args, 1, "" if kw.get("text") else b"", "" if kw.get("text") else b"")
        return real(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", run)


def run_watched(tmp_path, then, runner=pilot.run_subprocess):
    started = time.monotonic()
    try:
        pilot.run_pilot(runner=runner, **pilot_args(
            tmp_path, harbor=watched_harbor(tmp_path), timeout=20.0, process_sampler=ReadyTables(tmp_path, then),
            process_interval=0.05))
    except pilot.PilotError as err:
        return err, time.monotonic() - started
    return None, time.monotonic() - started


def test_a_table_that_cannot_be_read_in_the_middle_of_a_run_stops_harbor_for_certain(tmp_path, monkeypatch):
    break_ps(monkeypatch, "cannot-start")
    err, seconds = run_watched(tmp_path, "error")
    note_room("seconds", seconds, "< 12")
    assert seconds < 12  # well before the 20 s time limit
    assert isinstance(err, pilot.PilotError) and not isinstance(err, pilot.TokenLeak)
    assert (tmp_path / "stopped-politely").exists()  # Harbor got the chance to remove its containers
    assert gone(int((tmp_path / "child.pid").read_text()))  # and its group was ended
    record = read_record(tmp_path)
    assert record["status"] == "process-watch-failed"
    assert record["harbor_returncode"] != pilot.TIMEOUT_RETURNCODE
    assert record["process_watch"]["harbor"] == "stopped" and record["process_watch"]["stopped_harbor"] is True


def test_the_token_in_the_middle_of_a_run_stops_harbor_when_ps_exits_with_an_error(tmp_path, monkeypatch):
    break_ps(monkeypatch, "fails")
    err, seconds = run_watched(tmp_path, "token")
    note_room("seconds", seconds, "< 12")
    assert seconds < 12
    assert isinstance(err, pilot.TokenLeak) and FAKE_TOKEN not in str(err)
    assert (tmp_path / "stopped-politely").exists()
    assert gone(int((tmp_path / "child.pid").read_text()))
    record = read_record(tmp_path)
    assert record["status"] == "token-in-process-table"
    assert record["harbor_returncode"] != pilot.TIMEOUT_RETURNCODE
    assert record["process_watch"]["harbor"] == "stopped"
    assert "Harbor was stopped" in str(err)


def test_a_stop_that_fails_ends_harbor_another_way_and_the_record_says_so(tmp_path, monkeypatch):
    break_ps(monkeypatch, "cannot-start")

    def refuse(pid, sig):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "killpg", refuse)
    # With the group refusing signals, the runner cannot confirm it gone: keep its waits for that short.
    monkeypatch.setattr(pilot, "CONFIRM_SECONDS", 1.0)
    try:
        err, seconds = run_watched(tmp_path, "token", runner=functools.partial(pilot.run_subprocess, term_grace=1.0))
        note_room("seconds", seconds, "< 12")
        assert seconds < 12
        assert isinstance(err, pilot.TokenLeak)
        watch = read_record(tmp_path)["process_watch"]
        assert watch["harbor"] == "stopped"  # Harbor itself was ended
        assert "Operation not permitted" in watch["stop_error"]  # but not through its group
    finally:
        child = tmp_path / "child.pid"
        if child.exists():
            try:
                os.kill(int(child.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


# --- the guard checks the Harbor that runs ------------------------------------------------------------------------------

def test_a_bare_harbor_name_is_found_once_on_path_and_that_file_is_checked_and_run(tmp_path, monkeypatch):
    on_path, decoy = tmp_path / "bin" / "harbor", tmp_path / "cwd" / "harbor"
    for path in (on_path, decoy):
        path.parent.mkdir(parents=True)
        path.write_text("#!/bin/sh\n")
        path.chmod(0o755)
    monkeypatch.chdir(decoy.parent)
    checked, runner = [], FakeRunner()
    pilot.run_pilot(runner=runner, **pilot_args(tmp_path, harbor=Path("harbor"), harbor_check=checked.append,
                                                base_env={"PATH": str(on_path.parent)}))
    assert checked == [on_path, on_path]
    assert runner.calls[0][0][0] == str(on_path)


# --- what the record and the message say ---------------------------------------------------------------------------------

def test_a_token_seen_only_after_harbor_ended_is_reported_so_and_the_containers_are_removed(tmp_path):
    import threading

    docker = FakeDocker()
    fake = FakeRunner(docker=docker, containers=["web-signup__python__abc__env"])
    ended = threading.Event()

    def runner(*args, **kw):
        code = fake(*args, **kw)
        ended.set()
        return code

    def tables() -> bytes:  # the token only in the reading taken on the main thread after Harbor returned
        if ended.is_set() and threading.current_thread() is threading.main_thread():
            return clean_table() + f"  404 leftover --token {FAKE_TOKEN}\n".encode()
        return clean_table()

    with pytest.raises(pilot.TokenLeak) as err:
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, docker=docker, process_sampler=tables))
    assert "after Harbor had ended" in str(err.value) and "was stopped" not in str(err.value)
    assert docker.removed == ["web-signup__python__abc__env"]
    assert read_record(tmp_path)["process_watch"]["harbor"] == "not-stopped"


def test_an_error_while_recording_the_watch_never_skips_the_leak_scan(tmp_path, monkeypatch):
    def broken(job_dir):
        raise RuntimeError("cannot read the agent's phases")

    monkeypatch.setattr(pilot, "agent_windows", broken)
    with pytest.raises(pilot.TokenLeak):
        pilot.run_pilot(runner=FakeRunner(leak=True), **pilot_args(tmp_path))
    assert read_record(tmp_path)["status"] == "token-leak"


def test_the_token_is_never_handed_over_under_a_name_the_patched_harbor_would_put_on_the_command_line(
        tmp_path, monkeypatch):
    from dodambench import harbor_patch

    # as if the patch passed only the API key by name: the OAuth token would go as NAME=VALUE
    monkeypatch.setattr(harbor_patch, "CREDENTIALS_BY_NAME", ("ANTHROPIC_API_KEY",), raising=False)
    runner = FakeRunner()
    with pytest.raises(pilot.PilotError) as err:
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, token_file=tmp_path / "missing"))
    assert "CLAUDE_CODE_OAUTH_TOKEN" in str(err.value) and "token file" not in str(err.value)
    assert runner.calls == []


# --- the review of the guard and the cleanup ---------------------------------------------------------------------------

def test_the_guard_is_shared_by_batches_with_different_output_folders(tmp_path):
    first = pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, max_agent_minutes_per_5h=3))
    assert first["runs"][0]["status"] == "ok"
    runner = FakeRunner()
    second = pilot.run_pilot(runner=runner, **pilot_args(tmp_path, out_root=tmp_path / "elsewhere",
                                                         max_agent_minutes_per_5h=3))
    assert second["runs"][0]["status"] == "not-started" and "guard" in second["runs"][0]["reason"]
    assert runner.calls == []


def test_the_cleanup_leaves_other_trials_of_the_same_task_and_language_alone(tmp_path):
    docker = FakeDocker()
    runner = FakeRunner(interrupt=True, docker=docker,
                        containers=["web-signup__python__abc__env", "web-signup__python__someoneelse__env"])
    with pytest.raises(KeyboardInterrupt):
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, docker=docker))
    assert docker.removed == ["web-signup__python__abc__env"]
    assert docker.projects == ["web-signup__python__someoneelse__env"]


def test_nothing_is_removed_when_harbor_never_started(tmp_path):
    docker = FakeDocker()

    def harbor_missing(cmd, env, log_path, timeout, on_start=None):
        docker.projects.append("web-signup__python__someoneelse__env")  # another run, started meanwhile
        raise FileNotFoundError("harbor")

    with pytest.raises(FileNotFoundError):
        pilot.run_pilot(runner=harbor_missing, **pilot_args(tmp_path, docker=docker))
    assert docker.removed == []


def test_containers_left_after_harbor_exits_on_its_own_are_removed(tmp_path):
    docker = FakeDocker()
    runner = FakeRunner(docker=docker, containers=["web-signup__python__abc__env"])
    summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path, docker=docker))
    assert docker.removed == ["web-signup__python__abc__env"]
    assert summary["runs"][0]["status"] == "ok"


def test_containers_that_stay_after_harbor_exits_on_its_own_stop_the_batch(tmp_path):
    docker = FakeDocker(stuck=["web-signup__python__abc__env"])
    runner = FakeRunner(returncode=1, docker=docker, containers=["web-signup__python__abc__env"])
    with pytest.raises(pilot.PilotError) as err:
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, docker=docker, languages=["python", "go"]))
    assert "web-signup__python__abc__env" in str(err.value)
    assert len(runner.calls) == 1


def test_leftover_containers_of_another_language_of_the_task_keep_a_run_from_starting(tmp_path):
    runner = FakeRunner()
    docker = FakeDocker(leftovers=["web-signup__go__old__env"])
    summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path, docker=docker))
    assert runner.calls == [] and summary["runs"][0]["status"] == "not-started"
    assert "web-signup__go__old__env" in summary["runs"][0]["reason"]


def test_processes_harbor_leaves_behind_when_it_exits_on_its_own_are_ended(tmp_path):
    code = pilot.run_subprocess(start_stand_in(tmp_path, "exit"), dict(os.environ), tmp_path / "h.log", 30.0,
                                grace=2.0, term_grace=2.0)
    pid = int((tmp_path / "child.pid").read_text())
    try:
        assert code == 0
        assert gone(pid, within=5.0)
    finally:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def test_ctrl_c_reports_what_the_record_says(tmp_path):
    docker = FakeDocker(stuck=["web-signup__python__abc__env"])
    runner = FakeRunner(interrupt=True, docker=docker, containers=["web-signup__python__abc__env"])
    with pytest.raises(KeyboardInterrupt) as err:
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, docker=docker))
    notes = "\n".join(getattr(err.value, "__notes__", []))
    assert "python: interrupted" in notes and "web-signup__python__abc__env" in notes
    assert "python/record.json" in notes and "scanned" in notes


def test_main_prints_what_happened_after_ctrl_c_and_claims_nothing_else(monkeypatch, capsys):
    def interrupted(*args, **kwargs):
        err = KeyboardInterrupt()
        err.add_note("python: interrupted; containers left: web-signup__python__abc__env")
        raise err

    monkeypatch.setattr(pilot, "run_pilot", interrupted)
    code = pilot.main([str(TASKS / "web-signup"), "--lang", "python", "--claude-version", "2.1.326"])
    out = capsys.readouterr().err
    assert code == 130
    assert "containers left: web-signup__python__abc__env" in out and "containers removed" not in out


def test_the_final_scans_run_even_when_the_summary_cannot_be_written(tmp_path):
    (tmp_path / "out" / "20261117T070000Z" / "summary.json").mkdir(parents=True)  # the write will fail
    with pytest.raises(pilot.TokenLeak) as err:
        pilot.run_pilot(runner=FakeRunner(stray_leak=True), **pilot_args(tmp_path))
    assert "stray.log" in str(err.value)


# --- the five-hour guard as a whole: no lost time, one step, fail closed, whole writes, signals ----------------------

BENCH = TASKS.parent


def guard_entry(started, ended=None, agent=None, max_seconds=10800.0, ident="r1"):
    return {"id": ident, "batch": "b", "language": "go", "pid": 1, "started_at": started, "max_seconds": max_seconds,
            "ended_at": ended, "agent_seconds": agent}


def write_guard(folder: Path, *runs, raw=None) -> Path:
    path = folder / "pilot-guard.json"
    path.write_text(raw if raw is not None else json.dumps({"version": 1, "runs": list(runs)}))
    return path


def test_a_run_with_no_recorded_end_counts_its_whole_time_limit():
    runs = [guard_entry(NOW - 3600, max_seconds=10800.0)]
    assert pilot.agent_minutes(runs, NOW) == pytest.approx(180)
    d = pilot.guard_decision(runs, 30, NOW)
    assert not d.start and d.wait_until == NOW - 3600 + 10800 + 5 * 3600
    assert "no recorded end" in d.reason


def test_a_start_with_no_end_in_the_guard_file_keeps_a_run_from_starting(tmp_path):
    write_guard(tmp_path, guard_entry(NOW - 3600))
    runner = FakeRunner()
    summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path))
    assert runner.calls == [] and summary["runs"][0]["status"] == "not-started"
    assert "no recorded end" in summary["runs"][0]["reason"]


def test_a_pilot_sees_the_run_of_another_pilot_that_is_still_going(tmp_path):
    inner = {}

    class OverlappingRunner(FakeRunner):
        def __call__(self, cmd, env, log_path, timeout, on_start=None):
            other = FakeRunner()
            inner["summary"] = pilot.run_pilot(runner=other, **pilot_args(
                tmp_path, out_root=tmp_path / "elsewhere", timestamp="20261117T070100Z"))
            inner["calls"] = other.calls
            return super().__call__(cmd, env, log_path, timeout)

    pilot.run_pilot(runner=OverlappingRunner(), **pilot_args(tmp_path))
    assert inner["calls"] == [] and inner["summary"]["runs"][0]["status"] == "not-started"
    assert "guard" in inner["summary"]["runs"][0]["reason"]


def test_two_overlapping_pilots_both_keep_their_runs_in_the_guard(tmp_path):
    class OverlappingRunner(FakeRunner):
        def __call__(self, cmd, env, log_path, timeout, on_start=None):
            pilot.run_pilot(runner=FakeRunner(), **pilot_args(
                tmp_path, out_root=tmp_path / "elsewhere", timestamp="20261117T070100Z", max_agent_minutes_per_5h=1000))
            return super().__call__(cmd, env, log_path, timeout)

    pilot.run_pilot(runner=OverlappingRunner(), **pilot_args(tmp_path, max_agent_minutes_per_5h=1000))
    runs = json.loads((tmp_path / "pilot-guard.json").read_text())["runs"]
    assert sorted(r["batch"] for r in runs) == ["20261117T070000Z", "20261117T070100Z"]
    assert all(r["ended_at"] is not None for r in runs)


def test_two_pilots_cannot_both_pass_on_the_same_allowance(tmp_path, monkeypatch):
    real = pilot.start_decision
    other = {}

    def run_other():
        runner = FakeRunner()
        other["summary"] = pilot.run_pilot(runner=runner, **pilot_args(
            tmp_path, out_root=tmp_path / "elsewhere", timestamp="20261117T070100Z"))
        other["calls"] = runner.calls

    def decide_then_let_the_other_try(*args, **kwargs):
        decision = real(*args, **kwargs)
        if "thread" not in other:  # the other pilot decides while this one has decided but not yet recorded
            other["thread"] = threading.Thread(target=run_other)
            other["thread"].start()
            other["thread"].join(timeout=1.0)
        return decision

    monkeypatch.setattr(pilot, "start_decision", decide_then_let_the_other_try)
    pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path))
    waiting = time.monotonic()
    other["thread"].join(timeout=60)
    note_room("seconds until the other pilot ended", time.monotonic() - waiting, "< 60")
    assert other["calls"] == [] and other["summary"]["runs"][0]["status"] == "not-started"


@pytest.mark.parametrize("raw", [
    '{"version": 1, "runs": [',  # cut off
    "[]",
    '{"version": 1, "runs": null}',
    '{"runs": []}',  # no version: not this runner's format
    json.dumps({"version": 1, "runs": [guard_entry(NOW - 600, ended=float("nan"), agent=99999)]}),
])
def test_a_damaged_guard_file_starts_nothing_and_says_what_to_do(tmp_path, raw):
    write_guard(tmp_path, raw=raw)
    runner = FakeRunner()
    with pytest.raises(pilot.PilotError) as err:
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path))
    assert runner.calls == []
    assert "pilot-guard.json" in str(err.value) and "No run was started" in str(err.value)


@skip_as_root
def test_an_unreadable_guard_file_starts_nothing(tmp_path):
    path = write_guard(tmp_path, guard_entry(NOW - 600, ended=NOW - 60, agent=99999))
    path.chmod(0)
    runner = FakeRunner()
    try:
        with pytest.raises(pilot.PilotError) as err:
            pilot.run_pilot(runner=runner, **pilot_args(tmp_path))
    finally:
        path.chmod(0o600)
    assert runner.calls == [] and "No run was started" in str(err.value)


@skip_as_root
def test_a_guard_file_that_cannot_be_written_starts_nothing(tmp_path, monkeypatch):
    keys = tmp_path / "keys"
    keys.mkdir()
    monkeypatch.setenv("DODAM_PILOT_GUARD_DIR", str(keys))
    tf = token_file(keys)
    write_guard(keys)
    (keys / "pilot-guard.json.lock").write_text("")
    keys.chmod(0o500)
    runner = FakeRunner()
    try:
        with pytest.raises(pilot.PilotError) as err:
            pilot.run_pilot(runner=runner, **pilot_args(tmp_path, token_file=tf))
    finally:
        keys.chmod(0o700)
    assert runner.calls == [] and "cannot be written" in str(err.value) and "No run was started" in str(err.value)


def test_the_guard_file_is_private_and_reaches_the_disk(tmp_path, monkeypatch):
    synced = []
    real_fsync = os.fsync

    def fsync(fd):
        synced.append(fd)
        return real_fsync(fd)

    monkeypatch.setattr(pilot.os, "fsync", fsync)
    pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path))
    assert stat.S_IMODE((tmp_path / "pilot-guard.json").stat().st_mode) == 0o600
    assert len(synced) >= 2  # the run's start and its end


def test_a_guard_write_that_fails_leaves_the_old_file_whole_and_starts_nothing(tmp_path, monkeypatch):
    before = json.dumps({"version": 1, "runs": [guard_entry(NOW - 7 * 3600, ended=NOW - 6 * 3600, agent=60)]})
    path = write_guard(tmp_path, raw=before)

    def no_room(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(pilot.os, "replace", no_room)
    runner = FakeRunner()
    with pytest.raises(pilot.PilotError):
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path))
    assert runner.calls == [] and path.read_text() == before
    assert not [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


HARBOR_FAKE = """#!{python}
import os, signal, sys, time
args = sys.argv[1:]
out = os.environ["STAND_IN_DIR"]
mode = os.environ.get("STAND_IN_MODE", "polite")
jobs, job = args[args.index("-o") + 1], args[args.index("--job-name") + 1]
os.makedirs(os.path.join(jobs, job, "web-signup__python__abc"), exist_ok=True)
open(os.path.join(out, "harbor.pid"), "w").write(str(os.getpid()))
def finish(code):
    open(os.path.join(out, "harbor-exit"), "w").write(repr(time.time()))
    sys.exit(code)
def stop(*_):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if mode == "slow-stop":
        time.sleep(2.0)  # Harbor removing its containers
    open(os.path.join(out, "harbor-stopped"), "w").write("1")
    finish(130)
signal.signal(signal.SIGINT, stop)
open(os.path.join(out, "harbor-ready"), "w").write("1")
if mode == "signal-parent":
    os.kill(os.getppid(), signal.SIGTERM)  # the pilot gets a stop signal while Harbor runs
if mode == "leave-child":
    import subprocess
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    open(os.path.join(out, "child.pid"), "w").write(str(child.pid))
    finish(0)
if mode == "exit":
    finish(0)
time.sleep(120)
"""

PILOT_DRIVER = """
import functools, json, os, signal, sys
from pathlib import Path
bench, tmp = sys.argv[1], Path(sys.argv[2])
stage = sys.argv[3] if len(sys.argv) > 3 else ""
sig = int(sys.argv[4]) if len(sys.argv) > 4 else int(signal.SIGTERM)
sys.path.insert(0, bench)
from dodambench import frame, pilot

# the pilot's batch of the frame keeps its lock and its state in the test's own folder, and has the test's tools
frame.ROOT = tmp / "frame-root"
frame.use_tools(**json.loads(sys.argv[5]))


def poke():
    os.kill(os.getpid(), sig)


class NoContainers:
    def leftovers(self, prefix):
        return []

    def remove(self, prefix):
        (tmp / "containers-step").write_text(prefix)
        return []


runner = functools.partial(pilot.run_subprocess, grace=10.0, term_grace=2.0)
if stage == "before-harbor":
    real_runner = runner

    def runner(*args, **kwargs):
        poke()
        return real_runner(*args, **kwargs)
if stage == "scans":
    real_check = pilot.check_for_token

    def check(*args, **kwargs):
        poke()
        return real_check(*args, **kwargs)
    pilot.check_for_token = check
if stage == "leftover":
    real_leftover = pilot.end_leftover_processes

    def leftover(*args, **kwargs):
        poke()
        return real_leftover(*args, **kwargs)
    pilot.end_leftover_processes = leftover
if stage == "guard-end":
    real_end = pilot.end_guard_run

    def end(*args, **kwargs):
        poke()
        return real_end(*args, **kwargs)
    pilot.end_guard_run = end

try:
    pilot.run_pilot(task_path=Path(bench) / "tasks" / "web-signup", languages=["python"], out_root=tmp / "out",
                    token_file=tmp / "claude-token", harbor=tmp / "harbor", claude_version="2.1.326",
                    base_env={"PATH": os.environ.get("PATH", ""), "STAND_IN_DIR": str(tmp),
                              "STAND_IN_MODE": os.environ.get("STAND_IN_MODE", "polite")},
                    image_check=lambda image: None, docker=NoContainers(), timestamp="20261117T070000Z",
                    runner=runner, harbor_check=lambda harbor: None)  # the stand-in is not the pinned Harbor
except KeyboardInterrupt as err:
    (tmp / "notes.txt").write_text("\\n".join(getattr(err, "__notes__", [])))
    sys.exit(128 + getattr(err, "signum", 2))
"""


def make_harbor(tmp_path) -> Path:
    harbor = tmp_path / "harbor"
    harbor.write_text(HARBOR_FAKE.replace("{python}", sys.executable))
    harbor.chmod(0o755)
    return harbor


def launch_pilot(tmp_path, stage="", sig=signal.SIGTERM, mode="polite"):
    token_file(tmp_path)
    make_harbor(tmp_path)
    (tmp_path / "driver.py").write_text(PILOT_DRIVER)
    with open(tmp_path / "pilot-stderr.txt", "wb") as said:
        return subprocess.Popen([sys.executable, str(tmp_path / "driver.py"), str(BENCH), str(tmp_path), stage,
                                 str(int(sig)), json.dumps(dict(frame.TOOLS))], env={**os.environ, "STAND_IN_MODE": mode},
                                stdout=subprocess.DEVNULL, stderr=said)


def start_pilot_process(tmp_path):
    proc = launch_pilot(tmp_path)
    end = time.monotonic() + 60
    while not (tmp_path / "harbor-ready").exists():
        assert proc.poll() is None and time.monotonic() < end, "the pilot did not start the stand-in Harbor"
        time.sleep(0.05)
    note_room("seconds until the pilot started the stand-in Harbor", time.monotonic() - (end - 60), "< 60")
    return proc


def stop_stray_harbor(tmp_path, proc):
    if proc.poll() is None:
        proc.kill()
        proc.wait()
    for name in ("harbor.pid", "child.pid"):
        try:
            os.kill(int((tmp_path / name).read_text()), signal.SIGKILL)
        except (OSError, ValueError):
            pass


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP])
def test_sigterm_and_hangup_are_handled_like_ctrl_c(tmp_path, sig):
    proc = start_pilot_process(tmp_path)
    try:
        proc.send_signal(sig)
        waiting = time.monotonic()
        assert proc.wait(timeout=120) == 128 + sig
        note_room("seconds until the pilot ended", time.monotonic() - waiting, "< 120")
        assert (tmp_path / "harbor-stopped").exists()  # Harbor was asked to stop, as on Ctrl-C
        assert gone(int((tmp_path / "harbor.pid").read_text()))
        [run] = json.loads((tmp_path / "pilot-guard.json").read_text())["runs"]
        assert run["ended_at"] is not None and run["agent_seconds"] is not None
        record = json.loads((tmp_path / "out" / "20261117T070000Z" / "python" / "record.json").read_text())
        assert record["status"] == "interrupted"
        assert "scanned" in (tmp_path / "notes.txt").read_text()
    finally:
        stop_stray_harbor(tmp_path, proc)


def test_a_pilot_killed_outright_leaves_its_run_counted(tmp_path):
    proc = start_pilot_process(tmp_path)
    try:
        proc.send_signal(signal.SIGKILL)
        proc.wait(timeout=30)
        runner = FakeRunner()
        summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path, timestamp="20261117T080000Z", now=time.time))
        assert runner.calls == [] and summary["runs"][0]["status"] == "not-started"
        assert "no recorded end" in summary["runs"][0]["reason"]
    finally:
        stop_stray_harbor(tmp_path, proc)


# --- the smaller points of the third review -------------------------------------------------------------------------------

def test_every_final_scan_runs_and_every_failure_is_reported(tmp_path):
    def leaky(cmd, env, log_path, timeout, on_start=None):
        token = env["CLAUDE_CODE_OAUTH_TOKEN"]
        (Path(log_path).parents[1] / "stray.log").write_text(token)
        (tmp_path / "out" / "state.json").write_text(token)
        raise KeyboardInterrupt

    with pytest.raises(pilot.TokenLeak) as err:
        pilot.run_pilot(runner=leaky, **pilot_args(tmp_path))
    assert "batch folder" in str(err.value) and "state file" in str(err.value)
    assert FAKE_TOKEN not in str(err.value)


@pytest.mark.parametrize("damage", ["step result", "agent log"])
def test_a_run_without_every_step_of_the_task_is_not_ok(tmp_path, damage):
    def runner(cmd, env, log_path, timeout, on_start=None):
        code = FakeRunner()(cmd, env, log_path, timeout)
        jobs = Path(cmd[cmd.index("-o") + 1]) / cmd[cmd.index("--job-name") + 1]
        trial = next(jobs.glob("*/result.json"))
        if damage == "step result":
            data = json.loads(trial.read_text())
            data["step_results"] = data["step_results"][:1]
            trial.write_text(json.dumps(data))
        else:
            (trial.parent / "steps" / "change-1" / "agent" / "claude-code.txt").unlink()
        return code

    summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path))
    assert summary["runs"][0]["status"] == "incomplete"


@skip_as_root
@pytest.mark.parametrize("what", ["state", "guard"])
def test_a_failed_save_keeps_the_finished_run_in_the_summary_and_stops_the_batch(tmp_path, what, monkeypatch):
    keys = tmp_path / "keys"
    keys.mkdir()
    monkeypatch.setenv("DODAM_PILOT_GUARD_DIR", str(keys))
    tf = token_file(keys)
    if what == "state":
        (tmp_path / "out" / "state.json").mkdir(parents=True)

    class Runner(FakeRunner):
        def __call__(self, cmd, env, log_path, timeout, on_start=None):
            code = super().__call__(cmd, env, log_path, timeout)
            if what == "guard":
                keys.chmod(0o500)  # the guard can no longer be written when the run ends
            return code

    runner = Runner()
    try:
        with pytest.raises(pilot.PilotError):
            pilot.run_pilot(runner=runner, **pilot_args(tmp_path, token_file=tf, languages=["python", "go"]))
    finally:
        keys.chmod(0o700)
    summary = json.loads((tmp_path / "out" / "20261117T070000Z" / "summary.json").read_text())
    assert [(r["language"], r["status"]) for r in summary["runs"]] == [("python", "ok")]
    assert len(runner.calls) == 1


# --- the stop path, signal by signal, and the guard's remaining holes ----------------------------------------------------

def wait_for_file(path: Path, proc, within=60.0):
    end = time.monotonic() + within
    while not path.exists():
        assert proc.poll() is None and time.monotonic() < end, f"{path.name} did not appear"
        time.sleep(0.02)
    note_room("seconds until the file appeared", time.monotonic() - (end - within), f"< {within:g}")


@pytest.mark.parametrize("stage,sig", [
    ("before-harbor", signal.SIGTERM),
    ("running", signal.SIGTERM),
    ("stopping", signal.SIGTERM),
    ("stopping", signal.SIGHUP),
    ("stopping", signal.SIGINT),
    ("leftover", signal.SIGTERM),
    ("scans", signal.SIGTERM),
    ("guard-end", signal.SIGHUP),
])
def test_a_signal_at_any_stage_never_cuts_the_stop_short(tmp_path, stage, sig):
    mode = {"stopping": "slow-stop", "leftover": "leave-child", "scans": "exit", "guard-end": "exit"}.get(stage, "polite")
    proc = launch_pilot(tmp_path, stage=stage if stage in ("before-harbor", "leftover", "scans", "guard-end") else "",
                        sig=sig, mode=mode)
    try:
        if stage in ("running", "stopping"):
            wait_for_file(tmp_path / "harbor-ready", proc)
            proc.send_signal(sig)
        if stage == "stopping":  # a second and a third signal while Harbor takes 2 s to stop
            time.sleep(0.5)
            proc.send_signal(sig)
            time.sleep(0.5)
            proc.send_signal(sig)
        waiting = time.monotonic()
        assert proc.wait(timeout=120) == 128 + sig
        note_room("seconds until the pilot ended", time.monotonic() - waiting, "< 120")
        harbor_started = (tmp_path / "harbor.pid").exists()
        assert harbor_started == (stage != "before-harbor")
        if harbor_started:
            assert gone(int((tmp_path / "harbor.pid").read_text()), within=0.5)  # gone before the pilot ended
            assert (tmp_path / "containers-step").exists()
        if (tmp_path / "child.pid").exists():  # what Harbor left in its group is gone too
            assert gone(int((tmp_path / "child.pid").read_text()), within=0.5)
        assert "scanned" in (tmp_path / "notes.txt").read_text()
        [run] = json.loads((tmp_path / "pilot-guard.json").read_text())["runs"]
        assert run["ended_at"] is not None
        if (tmp_path / "harbor-exit").exists():  # closed only once Harbor was gone
            assert run["ended_at"] >= float((tmp_path / "harbor-exit").read_text())
    finally:
        stop_stray_harbor(tmp_path, proc)


def test_the_guard_entry_stays_open_while_harbor_is_not_confirmed_gone(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "_group_gone", lambda pgid, within: False, raising=False)
    runner = functools.partial(pilot.run_subprocess, grace=1.0, term_grace=1.0)
    env = {"PATH": os.environ.get("PATH", ""), "STAND_IN_DIR": str(tmp_path), "STAND_IN_MODE": "exit"}
    with pytest.raises(pilot.PilotError) as err:
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, harbor=make_harbor(tmp_path), base_env=env))
    assert "confirmed gone" in str(err.value)
    [run] = json.loads((tmp_path / "pilot-guard.json").read_text())["runs"]
    assert run["ended_at"] is None  # still counted at its whole possible duration


def test_an_open_entry_counts_the_longest_time_harbor_could_run_without_the_pilot(tmp_path):
    seen = {}

    class Peek(FakeRunner):
        def __call__(self, cmd, env, log_path, timeout, on_start=None):
            seen["entry"] = json.loads((tmp_path / "pilot-guard.json").read_text())["runs"][-1]
            return super().__call__(cmd, env, log_path, timeout)

    pilot.run_pilot(runner=Peek(), **pilot_args(tmp_path, timeout=600.0))
    harbor_own = pilot.harbor_time_limit(load_task(TASKS / "web-signup"))
    assert seen["entry"]["max_seconds"] >= harbor_own + pilot.STOP_GRACE_SECONDS + pilot.TERM_GRACE_SECONDS


def test_a_clock_set_back_during_a_run_keeps_the_guard_file_usable(tmp_path):
    clock = {"t": NOW}

    class ClockBack(FakeRunner):
        def __call__(self, cmd, env, log_path, timeout, on_start=None):
            clock["t"] = NOW - 3600
            return super().__call__(cmd, env, log_path, timeout)

    pilot.run_pilot(runner=ClockBack(), **pilot_args(tmp_path, now=lambda: clock["t"]))
    [run] = json.loads((tmp_path / "pilot-guard.json").read_text())["runs"]
    assert run["ended_at"] >= run["started_at"]
    again = pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, timestamp="20261117T080000Z",
                                                              now=lambda: clock["t"]))
    assert again["runs"][0]["status"] == "ok"


@skip_as_root
def test_a_failed_guard_end_is_reported_whatever_stopped_the_run(tmp_path, monkeypatch):
    keys = tmp_path / "keys"
    keys.mkdir()
    monkeypatch.setenv("DODAM_PILOT_GUARD_DIR", str(keys))
    tf = token_file(keys)
    docker = FakeDocker(stuck=["web-signup__python__abc__env"])

    class Runner(FakeRunner):
        def __call__(self, cmd, env, log_path, timeout, on_start=None):
            code = super().__call__(cmd, env, log_path, timeout)
            keys.chmod(0o500)  # the guard can no longer be written when the run ends
            return code

    runner = Runner(docker=docker, containers=["web-signup__python__abc__env"])
    try:
        with pytest.raises(pilot.PilotError) as err:
            pilot.run_pilot(runner=runner, **pilot_args(tmp_path, token_file=tf, docker=docker))
    finally:
        keys.chmod(0o700)
    said = str(err.value) + "\n" + "\n".join(getattr(err.value, "__notes__", []))
    assert "web-signup__python__abc__env" in said and "pilot-guard.json" in said


def test_waiting_says_why_and_until_when_and_reads_the_guard_again(tmp_path, capsys):
    other = guard_entry(NOW - 60, max_seconds=11160.0, ident="other")
    write_guard(tmp_path, other)
    slept = []
    clock = {"t": NOW}

    def sleep(seconds):
        slept.append(seconds)
        clock["t"] += seconds
        if len(slept) == 1:  # the other pilot finishes meanwhile
            write_guard(tmp_path, {**other, "ended_at": NOW, "agent_seconds": 60.0})

    summary = pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, wait_for_reset=True, sleep=sleep,
                                                                now=lambda: clock["t"]))
    assert summary["runs"][0]["status"] == "ok"
    assert slept and slept[0] <= 900  # a short step, then the guard file is read again
    said = capsys.readouterr().err
    assert "waiting until" in said and "no recorded end" in said


def test_a_signal_while_the_start_is_decided_stops_the_batch_before_any_wait(tmp_path, monkeypatch):
    clock = {"t": NOW}
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        clock["t"] += seconds

    def decide_and_get_a_signal(*args, **kwargs):
        os.kill(os.getpid(), signal.SIGTERM)  # held while the start is decided
        return pilot.Decision(False, "not yet", clock["t"] + 600)

    monkeypatch.setattr(pilot, "start_decision", decide_and_get_a_signal)
    runner = FakeRunner()
    with pytest.raises(KeyboardInterrupt):
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, wait_for_reset=True, sleep=sleep,
                                                    now=lambda: clock["t"]))
    assert slept == [] and runner.calls == []


def test_a_signal_while_the_frames_batch_opens_is_held_and_the_batch_ends_with_the_run(tmp_path, monkeypatch):
    """A stop signal that comes while the run opens the frame's batch, after the batch is open and before the run
    holds its end, is held: Harbor is not started, and the batch is closed with the run's other steps, never left
    open with its lock."""
    real = frame.batch
    opened = []

    class OpenThenSignal:
        def __init__(self, **options):
            self.inner = real(**options)

        def __enter__(self):
            made = self.inner.__enter__()
            opened.append(made)
            os.kill(os.getpid(), signal.SIGTERM)  # the batch is open; the run does not hold its end yet
            return made

        def __exit__(self, *exc):
            return self.inner.__exit__(*exc)

    monkeypatch.setattr(frame, "batch", OpenThenSignal)
    runner = FakeRunner()
    with pytest.raises(KeyboardInterrupt):
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path))
    assert runner.calls == []
    assert len(opened) == 1 and opened[0]._closed, "the frame's batch was left open"
    assert frame._current is None



def test_the_stop_says_what_it_is_doing(tmp_path):
    proc = launch_pilot(tmp_path, mode="slow-stop")
    try:
        wait_for_file(tmp_path / "harbor-ready", proc)
        proc.send_signal(signal.SIGTERM)
        time.sleep(0.5)
        proc.send_signal(signal.SIGINT)  # held: Harbor takes 2 s to stop
        waiting = time.monotonic()
        assert proc.wait(timeout=120) == 128 + signal.SIGTERM
        note_room("seconds until the pilot ended", time.monotonic() - waiting, "< 120")
        said = (tmp_path / "pilot-stderr.txt").read_text()
        assert "stopping Harbor" in said and "exit when the cleanup is done" in said
        assert "SIGINT" in said and "held" in said
    finally:
        stop_stray_harbor(tmp_path, proc)


def test_a_signal_as_the_last_run_ends_still_gets_the_summary_and_the_final_scans(tmp_path, monkeypatch):
    real_enter = pilot.SignalGate.enter
    sent = []

    def enter(self):
        if not sent and sys._getframe(1).f_code.co_name == "run_pilot":
            sent.append(True)  # the first time run_pilot itself starts holding, after its last run
            os.kill(os.getpid(), signal.SIGTERM)
        return real_enter(self)

    monkeypatch.setattr(pilot.SignalGate, "enter", enter)
    with pytest.raises(KeyboardInterrupt) as err:
        pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path))
    assert sent
    assert "scanned" in "\n".join(getattr(err.value, "__notes__", []))


def test_a_task_without_time_limits_gets_a_clear_message(tmp_path):
    task = load_task(TASKS / "web-signup")
    task.limits.pop("agent_timeout_sec")
    with pytest.raises(pilot.PilotError) as err:
        pilot.harbor_time_limit(task)
    assert "agent_timeout_sec" in str(err.value) and task.id in str(err.value)
    with pytest.raises(pilot.PilotError):
        pilot.open_run_seconds(task, 600.0)



# --- every step of the stop and the cleanup is independent of the others ----------------------------------------------

class CountingDocker(FakeDocker):
    def __init__(self, broken=False, stuck=False):
        super().__init__()
        self.calls, self.broken, self.stays = [], broken, stuck

    def remove(self, prefix):
        self.calls.append(prefix)
        if self.broken:
            raise RuntimeError("docker broke")
        if self.stays:  # this run's container will not go
            self.projects.append("web-signup__python__abc__env")
            self.stuck = ["web-signup__python__abc__env"]
        return super().remove(prefix)


class BrokenLog:
    """Harbor's log on a full disk: Harbor writes to its file, the pilot's own lines fail."""

    def __init__(self, f):
        self._f = f

    def fileno(self):
        return self._f.fileno()

    def write(self, data):
        raise OSError(28, "No space left on device (log broke)")

    def flush(self):
        raise OSError(28, "No space left on device (log broke)")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._f.close()


class BrokenStream:
    def write(self, text):
        raise OSError("messages broke")

    def flush(self):
        raise OSError("messages broke")


def fail_first_call(real, err):
    calls = []

    def wrapper(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise err
        return real(*args, **kwargs)
    return wrapper


STOP_STEPS = {"log": "log broke", "containers": "docker broke", "scan": "scan broke", "guard": "guard broke",
              "record": "record broke", "messages": "could not be printed",
              "stuck": "web-signup__python__abc__env"}


@pytest.mark.parametrize("path", ["signal", "time-limit"])
@pytest.mark.parametrize("fault", sorted(set(STOP_STEPS) - {"stuck"}) + ["containers+record", "stuck+record"])
def test_a_failing_step_of_the_stop_never_skips_the_stop_or_another_step(tmp_path, monkeypatch, fault, path):
    faults = set(fault.split("+"))  # two steps fail together in the last two cases
    docker = CountingDocker(broken="containers" in faults, stuck="stuck" in faults)
    if "log" in faults:
        real_open = open

        def fake_open(file, mode="r", *args, **kwargs):
            f = real_open(file, mode, *args, **kwargs)
            return BrokenLog(f) if str(file).endswith("harbor.log") and "a" in mode else f
        monkeypatch.setattr(pilot, "open", fake_open, raising=False)
    if "scan" in faults:
        monkeypatch.setattr(pilot, "check_for_token", fail_first_call(pilot.check_for_token, RuntimeError("scan broke")))
    if "guard" in faults:
        def broken_end(*args, **kwargs):
            raise OSError("guard broke")
        monkeypatch.setattr(pilot, "end_guard_run", broken_end)
    if "record" in faults:
        monkeypatch.setattr(pilot, "_write_record", fail_first_call(pilot._write_record, OSError("record broke")))
    if "messages" in faults:
        monkeypatch.setattr(sys, "stderr", BrokenStream())
    env = {"PATH": os.environ.get("PATH", ""), "STAND_IN_DIR": str(tmp_path),
           "STAND_IN_MODE": "signal-parent" if path == "signal" else "polite"}
    extra = {"timeout": 2.0} if path == "time-limit" else {}
    runner = functools.partial(pilot.run_subprocess, grace=5.0, term_grace=1.0)
    err = None
    try:
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, harbor=make_harbor(tmp_path), base_env=env,
                                                    docker=docker, **extra))
    except BaseException as caught:  # the signal path ends in an interrupt
        err = caught
    harbor_pid = int((tmp_path / "harbor.pid").read_text())
    harbor_gone = gone(harbor_pid, within=0.5)
    if not harbor_gone:
        os.kill(harbor_pid, signal.SIGKILL)
    report = "" if err is None else str(err) + "\n" + "\n".join(getattr(err, "__notes__", []))
    run_dir = tmp_path / "out" / "20261117T070000Z" / "python"

    assert harbor_gone  # the stop came first, whatever failed after it
    if "log" not in faults:
        assert b"pilot: " in (run_dir / "harbor.log").read_bytes()
    assert docker.calls  # the containers step ran
    if "record" not in faults:
        assert (run_dir / "record.json").exists()  # the record was written
        record = json.loads((run_dir / "record.json").read_text())
        if "scan" not in faults:
            assert record["leak_scan"] is not None
    [entry] = json.loads((tmp_path / "pilot-guard.json").read_text())["runs"]
    if "guard" not in faults:
        assert entry["ended_at"] is not None
    summary = json.loads((tmp_path / "out" / "20261117T070000Z" / "summary.json").read_text())
    assert [r["language"] for r in summary["runs"]] == ["python"]
    if "messages" in faults:  # a failed print cannot be reported by printing: the summary keeps it
        assert summary["unprinted_messages"]
    if err is None:  # only a failed print leaves a run that hit its time limit without an error
        assert faults == {"messages"} and path == "time-limit"
    else:
        assert "scanned" in report  # the final scans ran
        for step in faults:  # and every failure is in the report
            assert STOP_STEPS[step] in report


def test_a_group_already_confirmed_gone_is_not_stopped_again(tmp_path, monkeypatch):
    stopped = []
    real_confirm = pilot._confirm_gone

    def confirm_then_get_a_signal(pgid):
        real_confirm(pgid)
        raise KeyboardInterrupt  # a stop signal right after the check

    monkeypatch.setattr(pilot, "_confirm_gone", confirm_then_get_a_signal)
    monkeypatch.setattr(pilot, "stop_process_group", lambda *args, **kwargs: stopped.append(args))
    env = {**os.environ, "STAND_IN_DIR": str(tmp_path), "STAND_IN_MODE": "exit"}
    cmd = [str(make_harbor(tmp_path)), "run", "-o", str(tmp_path / "jobs"), "--job-name", "j"]
    with pytest.raises(KeyboardInterrupt):
        pilot.run_subprocess(cmd, env, tmp_path / "h.log", 30.0, grace=1.0, term_grace=1.0)
    assert stopped == []


def test_a_task_without_time_limits_is_refused_with_the_other_argument_checks(tmp_path, monkeypatch):
    real_load = pilot.load_task

    def load_without_limits(path):
        task = real_load(path)
        task.limits.pop("verifier_timeout_sec")
        return task

    monkeypatch.setattr(pilot, "load_task", load_without_limits)
    runner = FakeRunner()
    with pytest.raises(pilot.PilotError) as err:
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, timeout=600.0))
    assert "verifier_timeout_sec" in str(err.value)
    assert runner.calls == [] and not (tmp_path / "out").exists()  # refused before anything was made



class CloseFails:
    """Harbor's log that cannot be closed at the end."""

    def __init__(self, f):
        self._f = f

    def fileno(self):
        return self._f.fileno()

    def write(self, data):
        return self._f.write(data)

    def flush(self):
        return self._f.flush()

    def close(self):
        self._f.close()
        raise OSError("close broke")


def test_a_step_that_fails_inside_a_run_that_ended_on_its_own_stops_the_batch(tmp_path, monkeypatch):
    real_open = open

    def fake_open(file, mode="r", *args, **kwargs):
        f = real_open(file, mode, *args, **kwargs)
        return CloseFails(f) if str(file).endswith("harbor.log") and "a" in mode else f

    monkeypatch.setattr(pilot, "open", fake_open, raising=False)
    started = []

    def runner(cmd, env, log_path, timeout, on_start=None):
        started.append(cmd)
        return pilot.run_subprocess(cmd, env, log_path, timeout, grace=1.0, term_grace=1.0)

    env = {"PATH": os.environ.get("PATH", ""), "STAND_IN_DIR": str(tmp_path), "STAND_IN_MODE": "exit"}
    with pytest.raises(pilot.PilotError) as err:
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path, harbor=make_harbor(tmp_path), base_env=env,
                                                    languages=["python", "go"]))
    assert len(started) == 1  # the second language never started
    assert "close broke" in str(err.value) + "\n".join(getattr(err.value, "__notes__", []))


def test_a_failed_print_keeps_a_good_batch_good_and_is_kept_in_the_summary(tmp_path, monkeypatch):
    other = guard_entry(NOW - 60, max_seconds=11160.0, ident="other")
    write_guard(tmp_path, other)
    clock = {"t": NOW}

    def sleep(seconds):
        clock["t"] += seconds
        write_guard(tmp_path, {**other, "ended_at": NOW, "agent_seconds": 60.0})  # the other pilot finishes

    monkeypatch.setattr(sys, "stderr", BrokenStream())  # the waiting message cannot be printed
    summary = pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, wait_for_reset=True, sleep=sleep,
                                                                now=lambda: clock["t"]))
    assert summary["runs"][0]["status"] == "ok"
    saved = json.loads((tmp_path / "out" / "20261117T070000Z" / "summary.json").read_text())
    assert any("waiting until" in m["message"] and "messages broke" in m["error"] for m in saved["unprinted_messages"])



# --- the description, sentence by sentence ---------------------------------------------------------------------------

def test_every_pilot_of_this_user_shares_one_guard_whatever_its_token_file(tmp_path):
    first_keys, second_keys = tmp_path / "a", tmp_path / "b"
    first_keys.mkdir()
    second_keys.mkdir()
    first = pilot.run_pilot(runner=FakeRunner(), **pilot_args(tmp_path, token_file=token_file(first_keys),
                                                              max_agent_minutes_per_5h=3))
    assert first["runs"][0]["status"] == "ok"
    runner = FakeRunner()
    second = pilot.run_pilot(runner=runner, **pilot_args(tmp_path, token_file=token_file(second_keys),
                                                         out_root=tmp_path / "elsewhere", max_agent_minutes_per_5h=3))
    assert second["runs"][0]["status"] == "not-started" and "guard" in second["runs"][0]["reason"]
    assert runner.calls == []


def test_leftovers_of_a_task_with_a_long_id_keep_a_run_from_starting(tmp_path, monkeypatch):
    long_id = "web-signup-with-a-much-longer-task-id"
    real_load = pilot.load_task

    def load_with_a_long_id(path):
        task = real_load(path)
        task.meta["id"] = long_id
        return task

    monkeypatch.setattr(pilot, "load_task", load_with_a_long_id)
    trial = f"{long_id}__go"[:32].rstrip("_-") + "__old1234"  # Harbor's own rule for a trial's name
    docker = FakeDocker(leftovers=[f"{trial}__env"])
    runner = FakeRunner()
    summary = pilot.run_pilot(runner=runner, **pilot_args(tmp_path, docker=docker))
    assert runner.calls == [] and summary["runs"][0]["status"] == "not-started"
    assert f"{trial}__env" in summary["runs"][0]["reason"]


def test_a_token_file_inside_the_repository_is_refused(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "bench").mkdir(parents=True)
    monkeypatch.setattr(pilot, "REPO", repo, raising=False)
    with pytest.raises(pilot.PilotError) as err:
        pilot.read_token(token_file(repo / "bench"))
    assert "repository" in str(err.value) and FAKE_TOKEN not in str(err.value)


# --- a stop the process-table watch asks for is the runner's own stop -------------------------------------------------
# One stop owns Harbor's process group: the runner's, with signals held, the group stopped first, every later step
# through the step helper, the run closed in the five-hour guard and the failure reported like any other.

COUNTING_HARBOR = """#!{python}
import os, signal, sys, time
out = {out!r}
def on_int(*_):
    n = len([p for p in os.listdir(out) if p.startswith("sigint-")]) + 1
    open(out + "/sigint-" + str(n), "w").write("1")
    time.sleep(1.5)  # a stop that takes a moment: Harbor removing its containers
    sys.exit(0)
signal.signal(signal.SIGINT, on_int)
open(out + "/ready", "w").write("1")
time.sleep(30)
"""


def counting_harbor(tmp_path) -> Path:
    path = tmp_path / "bin" / "harbor"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(COUNTING_HARBOR.format(python=sys.executable, out=str(tmp_path)))
    path.chmod(0o755)
    return path


def run_counted(tmp_path):
    return pilot.run_pilot(runner=pilot.run_subprocess, **pilot_args(
        tmp_path, harbor=counting_harbor(tmp_path), timeout=30.0, process_sampler=ReadyTables(tmp_path, "token"),
        process_interval=0.05))


def test_a_watch_stop_is_the_runners_own_stop_and_is_reported_like_any_other_failure(tmp_path):
    with pytest.raises(pilot.TokenLeak) as err:
        run_counted(tmp_path)
    assert FAKE_TOKEN not in str(err.value)
    log = (tmp_path / "out" / "20261117T070000Z" / "python" / "harbor.log").read_text()
    assert "process-table watch" in log  # the runner's stop path wrote its line, through the step helper
    assert len(list(tmp_path.glob("sigint-*"))) == 1
    watch = read_record(tmp_path)["process_watch"]
    assert watch["harbor"] == "stopped" and "SIGINT" in watch["stop_signals"]
    assert watch.get("stopped_by") == "the watch"
    runs = pilot.Guard(pilot.guard_path()).read()
    assert runs and all(pilot._end(run) is not None for run in runs)  # the run is closed in the five-hour guard


def test_a_stop_signal_during_a_watch_stop_is_held_so_harbors_group_is_stopped_once(tmp_path):
    def poke_once_the_stop_has_begun():
        end = time.monotonic() + 20
        while not (tmp_path / "sigint-1").exists():
            if time.monotonic() > end:
                return
            time.sleep(0.01)
        os.kill(os.getpid(), signal.SIGINT)  # Harbor is still removing its containers for 1.5 s

    threading.Thread(target=poke_once_the_stop_has_begun, daemon=True).start()
    with pytest.raises(pilot.TokenLeak):
        run_counted(tmp_path)
    assert len(list(tmp_path.glob("sigint-*"))) == 1  # one stop of the group, not a second one on top


# --- every stop of Harbor's group reaches the watch's record ------------------------------------------------------------
# The places the group can be stopped: the time limit, a stop signal, an error, the watch, the leftover step, and a
# group that is dead or refuses signals. Each adds the signals it sent to the watch's list and records what began it.

class AfterTheFirstSigint:
    """Clean readings until the stand-in Harbor got the runner's SIGINT; then a reading that fails."""

    def __init__(self, tmp_path):
        self.sigint = tmp_path / "sigint-1"

    def __call__(self) -> bytes:
        if self.sigint.exists():
            raise OSError("ps could not run")
        return clean_table()


def test_a_watch_request_during_the_stop_after_a_stop_signal_records_that_stop(tmp_path):
    def poke_once_harbor_runs():
        end = time.monotonic() + 20
        while not (tmp_path / "ready").exists():
            if time.monotonic() > end:
                return
            time.sleep(0.01)
        time.sleep(0.2)
        os.kill(os.getpid(), signal.SIGINT)

    threading.Thread(target=poke_once_harbor_runs, daemon=True).start()
    with pytest.raises((pilot.PilotError, KeyboardInterrupt)) as err:
        pilot.run_pilot(runner=pilot.run_subprocess, **pilot_args(
            tmp_path, harbor=counting_harbor(tmp_path), timeout=30.0, process_sampler=AfterTheFirstSigint(tmp_path),
            process_interval=0.05))
    watch = read_record(tmp_path)["process_watch"]
    assert watch["harbor"] == "stopped" and watch["stop_signals"][:1] == ["SIGINT"]
    assert watch.get("stopped_by") == "a stop signal"
    assert "stop signal" in str(err.value)
    assert len(list(tmp_path.glob("sigint-*"))) == 1


def test_a_watch_request_during_the_stop_at_the_time_limit_records_that_stop(tmp_path):
    with pytest.raises(pilot.PilotError) as err:
        pilot.run_pilot(runner=pilot.run_subprocess, **pilot_args(
            tmp_path, harbor=counting_harbor(tmp_path), timeout=1.0, process_sampler=AfterTheFirstSigint(tmp_path),
            process_interval=0.05))
    record = read_record(tmp_path)
    assert record["harbor_returncode"] == pilot.TIMEOUT_RETURNCODE
    watch = record["process_watch"]
    assert watch["harbor"] == "stopped" and watch["stop_signals"][:1] == ["SIGINT"]
    assert watch.get("stopped_by") == "the time limit"
    assert "time limit" in str(err.value)


def test_an_error_while_harbor_runs_stops_its_group_and_lists_the_signals(tmp_path, monkeypatch):
    harbor = counting_harbor(tmp_path)
    request = pilot.StopRequest()
    request.sent = []

    def broken_wait(proc, timeout, stop_request):
        assert appears(tmp_path / "ready")
        raise RuntimeError("a fault in the runner")

    monkeypatch.setattr(pilot, "_wait_for", broken_wait)
    with pytest.raises(RuntimeError):
        pilot.run_subprocess([str(harbor)], dict(os.environ), tmp_path / "h.log", 30.0, grace=5.0, term_grace=1.0,
                             on_start=lambda proc: request)
    assert request.sent[:1] == ["SIGINT"]
    assert request.by == "an error"


LEAVING_HARBOR = """#!{python}
import subprocess, sys
out = {out!r}
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open(out + "/child.pid", "w").write(str(child.pid))
"""  # exits at once, leaving its child running in its group


def test_the_leftover_step_lists_its_signals_and_does_not_call_harbor_stopped(tmp_path):
    harbor = tmp_path / "bin" / "harbor"
    harbor.parent.mkdir(parents=True)
    harbor.write_text(LEAVING_HARBOR.format(python=sys.executable, out=str(tmp_path)))
    harbor.chmod(0o755)
    try:
        pilot.run_pilot(runner=functools.partial(pilot.run_subprocess, term_grace=2.0),
                        **pilot_args(tmp_path, harbor=harbor, timeout=30.0))
    except pilot.PilotError:
        pass
    watch = read_record(tmp_path)["process_watch"]
    assert "SIGTERM to what Harbor left" in watch["stop_signals"]
    assert watch["harbor"] == "not-stopped"  # Harbor itself ended on its own
    assert gone(int((tmp_path / "child.pid").read_text()))


def test_a_dead_uncollected_group_met_by_the_runners_stop_counts_as_gone(tmp_path, monkeypatch):
    # macOS answers a group signal to ended, uncollected processes with "Operation not permitted".
    real_kill = os.kill

    def dead_group(pgid, sig):
        real_kill(pgid, signal.SIGKILL)  # the group's only process ends now (or is already gone)...
        time.sleep(0.2)
        raise PermissionError(1, "Operation not permitted")  # ...and is not collected yet

    monkeypatch.setattr(os, "killpg", dead_group)
    with pytest.raises(pilot.TokenLeak) as err:
        run_counted(tmp_path)
    watch = read_record(tmp_path)["process_watch"]
    assert watch["stop_error"] is None and "not permitted" not in json.dumps(watch)
    assert watch["harbor"] == "ended-before-stop" and watch["stop_signals"] == []
    assert pilot.harbor_groups_left() == []
    assert "may still be running" not in str(err.value) + " ".join(getattr(err.value, "__notes__", []))


def test_a_stop_signal_right_after_the_watch_stop_is_raised_is_held(tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    gate, previous = pilot.SignalGate(), getattr(pilot._gates, "current", None)
    request = pilot.StopRequest()
    request.asked.set()
    pilot._gates.current = gate
    gate.install()
    interrupted = False
    try:
        with pytest.raises(pilot.WatchStop):
            pilot._wait_for(proc, 10.0, request)
        try:
            os.kill(os.getpid(), signal.SIGINT)  # before the stop path's first line could mark the stop as begun
            time.sleep(0.2)
        except KeyboardInterrupt:
            interrupted = True
    finally:
        gate.restore()
        pilot._gates.current = previous
        proc.kill()
        proc.wait()
    assert not interrupted and gate.held == [signal.SIGINT]


def appears(path, within=10.0):
    end = time.monotonic() + within
    while not path.exists() and time.monotonic() < end:
        time.sleep(0.01)
    if not path.exists():
        return False
    note_room("seconds until the file appeared", time.monotonic() - (end - within), f"< {within:g}")
    return True



def test_a_wait_for_a_file_or_a_stand_in_that_never_comes_gives_no_figure(tmp_path):
    """A figure of how long a wait took stands only where what it waited for came: a file that never appears, and a
    stand-in that is never ready, give none."""
    before = len(ROOM)
    assert appears(tmp_path / "never", within=0.05) is False
    wait_ready(tmp_path, within=0.05)
    assert ROOM[before:] == []


SIGHTED_HARBOR = """#!{python}
import os, subprocess, sys, time
out = {out!r}
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open(out + "/child.pid", "w").write(str(child.pid))
open(out + "/harbor.pid", "w").write(str(os.getpid()))
open(out + "/ready", "w").write("1")
time.sleep(30)
"""


def test_the_watch_killing_harbor_itself_as_a_sighted_process_is_recorded_as_the_watchs_stop(tmp_path):
    harbor = tmp_path / "bin" / "harbor"
    harbor.parent.mkdir(parents=True)
    harbor.write_text(SIGHTED_HARBOR.format(python=sys.executable, out=str(tmp_path)))
    harbor.chmod(0o755)

    def tables() -> bytes:  # Harbor's own command line shows the token
        if not (tmp_path / "ready").exists():
            return clean_table()
        pid = int((tmp_path / "harbor.pid").read_text())
        return clean_table() + f"{pid} {harbor} run -e CLAUDE_CODE_OAUTH_TOKEN={FAKE_TOKEN}\n".encode()

    with pytest.raises(pilot.TokenLeak) as err:
        pilot.run_pilot(runner=functools.partial(pilot.run_subprocess, term_grace=2.0), **pilot_args(
            tmp_path, harbor=harbor, timeout=30.0, process_sampler=tables, process_interval=0.05))
    watch = read_record(tmp_path)["process_watch"]
    assert watch["harbor"] == "stopped" and watch["stopped_harbor"] is True
    assert watch["stopped_by"] == "the watch"
    assert "already ended" not in str(err.value) and FAKE_TOKEN not in str(err.value)
    assert gone(int((tmp_path / "child.pid").read_text()))  # the runner ended what Harbor left



# --- the pilot's own calls of the container tool, and the tasks it gives Harbor ------------------------------------------

@pytest.fixture
def pilot_tools(tmp_path):
    """Stand-ins of the container tool, given to the frame through its parameter: the pilot's own calls reach them
    at the frame's place."""
    from dodambench import frame
    from frame_standins import Standins
    made = Standins(tmp_path / "standins")
    before = frame.use_tools(**made.tools())
    yield made
    frame.use_tools(**before)


LISTING = ["--filter", "label=com.docker.compose.project", "--format", '{{.ID}} {{.Label "com.docker.compose.project"}}']


def test_the_pilot_lists_harbors_containers_and_networks_by_compose_project_with_whole_ids_only(pilot_tools):
    pilot_tools.list_as("container", f"{'a1' * 6} web-signup__python__abc__env\nnot-an-id web-signup__go__x__env\n"
                                     f"{'b2' * 32}\n{'c3' * 6} other__y\n")
    containers = pilot.DockerContainers()
    assert containers._by_project("container") == {"web-signup__python__abc__env": ["a1" * 6], "other__y": ["c3" * 6]}
    assert pilot_tools.calls()[-1] == ["container", "ls", "-a", *LISTING]
    assert containers.leftovers("web-signup__") == ["web-signup__python__abc__env"]
    pilot_tools.list_as("network", f"{'d4' * 6} web-signup__python__abc__env\n")
    assert containers._by_project("network") == {"web-signup__python__abc__env": ["d4" * 6]}
    assert pilot_tools.calls()[-1] == ["network", "ls", *LISTING]


def test_a_listing_the_container_tool_does_not_give_stops_the_pilot_with_what_the_tool_said(pilot_tools):
    (pilot_tools.data / "down").write_text("")
    with pytest.raises(pilot.PilotError) as err:
        pilot.DockerContainers().leftovers("web-signup__")
    assert str(err.value) == "cannot list Docker containers: Cannot connect to the Docker daemon"


class UncheckableDocker(FakeDocker):
    """Containers that cannot be listed once Harbor has run."""

    def remove(self, prefix):
        raise pilot.PilotError("cannot list Docker containers: down")


def test_containers_that_could_not_be_checked_after_the_run_are_recorded_as_not_checked(tmp_path):
    docker = UncheckableDocker()
    try:
        pilot.run_pilot(runner=FakeRunner(docker=docker), **pilot_args(tmp_path, docker=docker))
    except pilot.PilotError:
        pass  # the failed step is reported with the run's other failures
    assert read_record(tmp_path)["containers_left"] == [
        "could not check: PilotError: cannot list Docker containers: down"]


def test_harbors_group_stopped_on_the_way_out_is_confirmed_gone_before_the_error_goes_on(tmp_path, monkeypatch):
    confirmed, started = [], []
    real_confirm = pilot._confirm_gone
    monkeypatch.setattr(pilot, "_confirm_gone", lambda pgid: (confirmed.append(pgid), real_confirm(pgid))[1])

    def failing_watch(proc):
        started.append(proc.pid)
        raise RuntimeError("the watch could not start")
    env = {**os.environ, "STAND_IN_DIR": str(tmp_path), "STAND_IN_MODE": "exit"}
    cmd = [str(make_harbor(tmp_path)), "run", "-o", str(tmp_path / "jobs"), "--job-name", "j"]
    with pytest.raises(RuntimeError):
        pilot.run_subprocess(cmd, env, tmp_path / "h.log", 30.0, grace=1.0, term_grace=1.0, on_start=failing_watch)
    assert confirmed == started and len(started) == 1
    assert started[0] not in pilot._live_groups


def test_each_place_a_judge_could_be_given_an_environment_or_a_credential_is_named(tmp_path):
    task = tmp_path / "t"
    (task / "tests").mkdir(parents=True)
    (task / "steps" / "s1" / "tests").mkdir(parents=True)
    (task / "task.toml").write_text(
        '[verifier]\nenvironment_mode = "separate"\nnetwork_mode = "no-network"\nenv = { A = "1" }\n\n'
        '[extra.inner.verifier]\nenv = { B = "1" }\n\n[[listed]]\nverifier = { env = ["C"] }\n')
    (task / "tests" / "clean.sh").write_text("echo hi\n")
    (task / "tests" / "extra.sh").write_text("echo $ANTHROPIC_AUTH_TOKEN\n")
    (task / "steps" / "s1" / "tests" / "a.txt").write_text("CLAUDE_CODE_OAUTH_TOKEN")
    trial = tmp_path / "job" / "trial"
    (trial / "other").mkdir(parents=True)
    (trial / "config.json").write_text(json.dumps({"agent": {"env": {"X": "1"}}, "verifier": {"env": {"D": "1"}}}))
    (trial / "other" / "config.json").write_text("{")  # not readable as JSON: passed over
    assert pilot.verifier_env_problems(task, tmp_path / "job") == [
        "task.toml: the verifier has environment variables (A)",
        "task.toml: the verifier has environment variables (B)",
        "task.toml: the verifier has environment variables (?)",
        "tests/extra.sh: names a credential variable",
        "steps/s1/tests/a.txt: names a credential variable",
        "trial/config.json: the verifier has environment variables (D)",
    ]


@pytest.mark.parametrize("name", ["CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"])
def test_every_credential_name_in_the_judges_files_is_named(tmp_path, name):
    task = tmp_path / "t"
    (task / "tests").mkdir(parents=True)
    (task / "task.toml").write_text('[verifier]\nenvironment_mode = "separate"\nnetwork_mode = "no-network"\n')
    (task / "tests" / "test.sh").write_text("echo " + name + "\n")
    assert pilot.verifier_env_problems(task) == ["tests/test.sh: names a credential variable"]


def test_the_pilot_gives_harbor_no_task_whose_judge_would_get_an_environment_or_a_credential(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "verifier_env_problems", lambda task_dir, job_dir=None: ["task.toml: x", "tests/y: z"])
    runner = FakeRunner()
    with pytest.raises(pilot.PilotError) as err:
        pilot.run_pilot(runner=runner, **pilot_args(tmp_path))
    assert str(err.value).startswith("refusing to run: task.toml: x; tests/y: z")
    assert runner.calls == []

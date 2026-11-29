"""Tests of the check on every commit of a pull request or a push, and of the check of a fork's paths.

Each test builds a small history in a temporary repository, runs check.py on it as the workflows do, and reads
its exit code and what it prints. The made-up offending texts are put together from parts, so that this file
does not trip the check itself.

Run: python3 -I -m unittest discover -s .github/commit-check
"""

import http.server
import itertools
import random
import json
import re
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECK = HERE / "check.py"
FORK_PATHS = HERE / "fork_paths.py"

# The project's kind of address, and the address GitHub uses for the commits it makes.
OWN_LOGIN = "someone-made-up"
OWN = f"1234567+{OWN_LOGIN}@users.noreply.github.com"
OLD_STYLE = "another-made-up@users.noreply.github.com"
GITHUB = "noreply" + "@" + "github.com"
PERSONAL = "someone" + "@" + "example.org"

# Offending texts, from parts.
C = "Cl" + "aude"
T = "D" + "OD"
TRACKER_CODE = T + "-" + "17"
TRACKER_CODE_LOWER = T.lower() + "-" + "4"
TRACKER_ADDRESS = "https://" + "lin" + "ear" + ".app/made-up/issue/x"
HOME_PATH = "/" + "Us" + "ers/" + "somebody-local/work/notes.md"
TOOL_PATH = "/" + "private/tmp/" + "cla" + "ude-" + "501/x/scratchpad/notes.txt"
PROJECT_SLUG = "~/." + "cla" + "ude/" + "projects/-" + "Us" + "ers-somebody-or" + "ca-projects-x/memory"
WORKSPACE_PATH = "x/" + "or" + "ca/" + "work" + "spaces/" + "dodam/commit-check"
TOOLING_ID = "te" + "rm" + "_" + "69feae12-f296-4431"
TASK_ID = "ta" + "sk" + "_" + "a96f649fe6a9"
AI_COAUTHOR = "Co-" + "Authored-" + "By: " + C + " <noreply@" + "anthrop" + "ic.com>"
HUMAN_COAUTHOR_PERSONAL = "Co-" + "authored-" + "by: A Person <" + PERSONAL + ">"
HUMAN_COAUTHOR_NOREPLY = "Co-" + "authored-" + "by: A Person <" + OWN + ">"
GENERATED = "\N{ROBOT FACE} " + "Gener" + "ated with " + "[" + C + " Code](https://example.org)"
OWN_EVENT = {"pull_request": {"number": 7, "title": "Fix", "body": "",
                              "head": {"ref": "fix", "repo": {"owner": {"login": "SomeOrg"}}}},
             "repository": {"owner": {"login": "SomeOrg"}}}
BUILT_AUTHOR_NAME = r"commit [0-9a-f]{12}: author name"
SILENT = "::error::GitHub's API did not answer"
PRIVATE_WORD = "Zorb" + "latt"  # stands for a name kept out of public text
PRIVATE_PATTERN = "(?i)zorbl" + "att|quix" + "otl"
FORK_WORD = "Quix" + "otl"
MARKER = "Mq" + "7xVr" + "Kp"  # a made-up word that the check must never print


class Repo:
    """A temporary repository with commits made under chosen names and addresses."""

    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "commit.gpgsign", "false")
        self.counter = 0

    def git(self, *args, env=None):
        full = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        full.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
        full.update(env or {})
        done = subprocess.run(["git", *args], cwd=self.root, env=full, capture_output=True)
        if done.returncode != 0:
            raise AssertionError(f"git {args} failed: {done.stderr!r}")
        return done.stdout.decode("utf-8", "replace").strip()

    def commit(self, message="Add a file", files=None, author=(OWN_LOGIN, OWN), committer=None, remove=()):
        self.counter += 1
        if files is None:
            files = {f"file{self.counter}.txt": f"line {self.counter}\n"}
        for name, content in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content)
            self.git("add", "-f", "--", name)
        for name in remove:
            self.git("rm", "-q", "--", name)
        committer = committer or author
        env = {"GIT_AUTHOR_NAME": author[0], "GIT_AUTHOR_EMAIL": author[1],
               "GIT_COMMITTER_NAME": committer[0], "GIT_COMMITTER_EMAIL": committer[1]}
        self.git("commit", "-q", "--allow-empty", "-m", message, env=env)
        return self.head()

    def head(self):
        return self.git("rev-parse", "HEAD")


def respond(handler, answer):
    """What a made-up GitHub sends: a JSON body with 200; for 404 GitHub's own error object; "hang" is slow and then
    502; ("html", code) an error page that is not JSON; ("redirect", path) a redirect; ("text", body) a 200 that is not
    JSON; (code, headers) an error with those headers; another number an error page."""
    if answer == "hang":
        time.sleep(3)
        answer = 502
    if answer == 404:
        answer = (404, {"Content-Type": "application/json"}, {"message": "Not Found"})
    if isinstance(answer, tuple) and answer[0] == "html":
        handler.send_error(answer[1])
        return
    if isinstance(answer, tuple) and answer[0] == "redirect":
        handler.send_response(302)
        handler.send_header("Location", answer[1])
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return
    if isinstance(answer, tuple) and answer[0] == "raw":  # an error whose JSON body cannot be read
        body = answer[2].encode()
        handler.send_response(answer[1])
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return
    if isinstance(answer, tuple) and answer[0] == "text":
        body = answer[1].encode()
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return
    if isinstance(answer, tuple):  # an error with headers, and a body when one is given
        body = json.dumps(answer[2]).encode() if len(answer) > 2 else b""
        handler.send_response(answer[0])
        for key, value in answer[1].items():
            handler.send_header(key, value)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return
    if isinstance(answer, int):
        handler.send_error(answer)
        return
    body = json.dumps(answer).encode()
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


PULL = {"number": 1, "changed_files": 0, "draft": False, "base": {"ref": "main"}}
PULL_VALUE = (1, 0, False, "main")  # what the row of a pull request gives for PULL: plain values of its own


class FakeGitHub:
    """GitHub's API for the paths a test names: each answer is JSON, or a number for an HTTP error."""

    def __init__(self, answers):
        self.answers = dict(answers)
        self.asked = []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                fake.asked.append(self.path)
                respond(self, fake.answers.get(self.path, 404))

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.env = {"GITHUB_API_URL": f"http://127.0.0.1:{self.server.server_address[1]}",
                    "GITHUB_REPOSITORY": "made-up/repo", "GITHUB_TOKEN": "made-up"}

    def close(self):
        self.server.shutdown()
        self.server.server_close()


REVIEWED = {"name": "private-check", "protection_rules": [{"type": "required_reviewers", "reviewers": [
    {"type": "User", "reviewer": {"login": "made-up"}}]}]}
REVIEWED_VALUE = (("required_reviewers", (("User", "made-up"),)),)  # the row's plain values for REVIEWED
NOBODY = {"name": "private-check", "protection_rules": [{"type": "required_reviewers", "reviewers": []}]}
UNREVIEWED = {"name": "private-check", "protection_rules": [{"type": "branch_policy"}]}
ENVIRONMENT_PATH = "/repos/made-up/repo/environments/private-check"


def clean_env(extra=None):
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("GITHUB_", "COMMIT_CHECK_", "FORK_", "GIT_"))}
    env.update(extra or {})
    return env


class RepoTestCase(unittest.TestCase):
    """A temporary repository and the check run on it as the workflows run it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.repo = Repo(self.dir / "repo")
        self.base = self.repo.commit("The base commit")

    def settings(self, expected=False, base=None, open_way=False, held="2026-11-27"):
        path = self.dir / "settings.json"
        path.write_text(json.dumps({"exempt_through": base or self.base, "private_pattern_expected": expected,
                                    "fork_way_open": open_way, "outside_runs_held_since": held}))
        return path

    def run_check(self, start, head=None, *, context="own", pattern=None, fork_pattern=None, expected=False,
                  event=None, verified=(), extra=(), env_extra=None, open_way=False, held="2026-11-27",
                  compare=None):
        head = head or self.repo.head()
        args = [sys.executable, "-I", str(CHECK), "--repo", str(self.repo.root), "--from", start, "--head", head,
                "--settings", str(self.settings(expected, open_way=open_way, held=held)), "--context", context,
                "--compare-settings", compare or start]
        if event is not None:
            event_path = self.dir / "event.json"
            event_path.write_text(json.dumps(event))
            args += ["--event", str(event_path)]
        verified_path = self.dir / "verified.txt"
        verified_path.write_text("".join(f"{sha}\n" for sha in verified))
        args += ["--verified-shas", str(verified_path), *extra]
        env = clean_env(env_extra)
        if pattern is not None:
            env["COMMIT_CHECK_PRIVATE_PATTERN"] = pattern
        if fork_pattern is not None:
            env["FORK_CHECK_PRIVATE_PATTERN"] = fork_pattern
        done = subprocess.run(args, capture_output=True, text=True, env=env, timeout=120)
        return done.returncode, done.stdout + done.stderr

    def run_quietly(self, start, *, event, extra=(), env=None):
        """The check in this process with no wait between the tries of GitHub's API, for answers that are none."""
        check = load("check.py")
        event_path = self.dir / "event-quiet.json"
        event_path.write_text(json.dumps(event))
        args = ["--repo", str(self.repo.root), "--from", start, "--head", "HEAD", "--settings", str(self.settings()),
                "--context", "own", "--compare-settings", start, "--verified-shas", os.devnull, "--event",
                str(event_path), *extra]
        return in_process(check.main, args, env or {}, check)

    def fake(self, answers):
        fake = FakeGitHub(answers)
        self.addCleanup(fake.close)
        return fake

    def assert_fails(self, result, sha, prop, hidden=()):
        code, out = result
        self.assertEqual(code, 1, out)
        self.assertIn(f"commit {sha[:12]}: {prop}", out)
        for text in hidden:
            self.assertNotIn(text, out)

    def assert_passes(self, result):
        code, out = result
        self.assertEqual(code, 0, out)


class CheckTest(RepoTestCase):

    def test_a_clean_history_passes_and_says_how_many_commits_it_checked(self):
        self.repo.commit("First change")
        self.repo.commit("Second change", author=("another-made-up", OLD_STYLE))
        code, out = self.run_check(self.base)
        self.assertEqual(code, 0, out)
        self.assertIn("2 commits checked", out)

    # Addresses.

    def test_a_personal_author_address_fails(self):
        sha = self.repo.commit("A change", author=("someone", PERSONAL), committer=(OWN_LOGIN, OWN))
        self.assert_fails(self.run_check(self.base), sha, "author address", hidden=[PERSONAL])

    def test_a_personal_committer_address_fails(self):
        sha = self.repo.commit("A change", committer=("someone", PERSONAL))
        self.assert_fails(self.run_check(self.base), sha, "committer address", hidden=[PERSONAL])

    def test_an_address_that_only_ends_like_the_no_reply_address_fails(self):
        address = "1+x@users.noreply.github.com.example.org"
        sha = self.repo.commit("A change", author=("x", address), committer=("x", address))
        self.assert_fails(self.run_check(self.base), sha, "author address")

    def test_a_bot_s_no_reply_address_fails(self):
        address = "158243242+some-agent[bot]@users.noreply.github.com"
        sha = self.repo.commit("A change", author=("some-agent[bot]", address), committer=(OWN_LOGIN, OWN))
        self.assert_fails(self.run_check(self.base), sha, "author address")

    def test_github_as_author_fails(self):
        sha = self.repo.commit("A change", author=("GitHub", GITHUB), committer=("GitHub", GITHUB))
        self.assert_fails(self.run_check(self.base, verified=[]), sha, "author address")

    def test_github_as_committer_without_github_s_signature_fails(self):
        sha = self.repo.commit("Merge a change", committer=("GitHub", GITHUB))
        self.assert_fails(self.run_check(self.base, verified=[]), sha, "committer address")

    def test_github_as_committer_fails_when_github_s_api_cannot_be_asked(self):
        sha = self.repo.commit("Merge a change", committer=("GitHub", GITHUB))
        check = load("check.py")
        args = ["--repo", str(self.repo.root), "--from", self.base, "--head", sha, "--settings", str(self.settings()),
                "--context", "own", "--compare-settings", self.base]
        env = {"GITHUB_TOKEN": "made-up", "GITHUB_REPOSITORY": "made-up/repo", "GITHUB_API_URL": "http://127.0.0.1:9"}
        code, out = in_process(check.main, args, env, check)
        self.assertEqual(code, 1, out)
        self.assertIn(SILENT, out)  # GitHub silent is said as such, never as a broken rule

    def test_github_as_committer_is_believed_only_on_what_github_s_api_says(self):
        sha = self.repo.commit("Merge a change", author=("Display Name", OWN), committer=("GitHub", GITHUB))
        cases = [({"sha": sha, "commit": {"verification": {"verified": True}, "committer": {"email": GITHUB}}}, 0),
                 ({"sha": sha, "commit": {"verification": {"verified": False}, "committer": {"email": GITHUB}}}, 1),
                 ({"sha": sha, "commit": {"verification": {"verified": True}, "committer": {"email": PERSONAL}}}, 1),
                 (404, 1)]  # an answer about another commit, or of another shape, is no answer: the table's test
        for answer, expected in cases:
            with self.subTest(answer=answer):
                fake = FakeGitHub({f"/repos/made-up/repo/commits/{sha}": answer})
                args = [sys.executable, "-I", str(CHECK), "--repo", str(self.repo.root), "--from", self.base,
                        "--head", sha, "--settings", str(self.settings()), "--context", "own",
                        "--compare-settings", self.base]
                done = subprocess.run(args, capture_output=True, text=True, env=clean_env(fake.env), timeout=120)
                fake.close()
                self.assertEqual(done.returncode, expected, done.stdout)
                if expected:
                    self.assertIn(f"commit {sha[:12]}: committer address", done.stdout)

    def test_github_as_committer_with_github_s_verified_signature_passes(self):
        sha = self.repo.commit("Merge a change", author=("Display Name", OWN), committer=("GitHub", GITHUB))
        self.assert_passes(self.run_check(self.base, verified=[sha]))

    # Names.

    def test_a_name_that_names_an_ai_fails(self):
        for name in (C, C.lower() + "_code", C + "Bot", "GPT-4o", "Some " + C + "와", "a-helper-b" + "ot"):
            with self.subTest(name=name):
                sha = self.repo.commit("A change", author=(name, OWN), committer=(OWN_LOGIN, OWN))
                self.assert_fails(self.run_check(sha + "~1"), sha, "author name")

    def test_a_login_that_names_an_ai_is_not_spared(self):
        address = "175728472+Co" + "pilot@users.noreply.github.com"
        sha = self.repo.commit("A change", author=("Co" + "pilot", address), committer=(OWN_LOGIN, OWN))
        self.assert_fails(self.run_check(self.base), sha, "author name")

    def test_a_committer_name_that_matches_the_private_pattern_fails_without_showing_it(self):
        sha = self.repo.commit("A change", author=(OWN_LOGIN, OWN), committer=(PRIVATE_WORD + " X", OWN))
        self.assert_fails(self.run_check(self.base, pattern=PRIVATE_PATTERN), sha, "committer name",
                          hidden=[PRIVATE_WORD])

    def test_the_login_of_the_address_passes_as_the_name_even_when_the_private_pattern_holds_it(self):
        self.repo.commit("A change", author=(OWN_LOGIN, OWN))
        self.assert_passes(self.run_check(self.base, pattern="(?i)someone-made-" + "up"))

    def test_the_author_name_github_puts_on_a_commit_it_signed_is_held_to_the_rules_for_names(self):
        for name, pattern in ((PRIVATE_WORD, PRIVATE_PATTERN), (C + " Code", None)):
            with self.subTest(name=name):
                sha = self.repo.commit("Merge a change", author=(name, OWN), committer=("GitHub", GITHUB))
                self.assert_fails(self.run_check(sha + "~1", pattern=pattern, verified=[sha]), sha, "author name",
                                  hidden=[PRIVATE_WORD])

    def test_a_commit_github_signed_must_carry_the_committer_name_github(self):
        sha = self.repo.commit("Merge a change", author=(OWN_LOGIN, OWN), committer=("Not GitHub", GITHUB))
        self.assert_fails(self.run_check(self.base, verified=[sha]), sha, "committer name")

    # Attribution in the message.

    def test_an_ai_co_author_line_fails(self):
        sha = self.repo.commit("A change\n\n" + AI_COAUTHOR)
        self.assert_fails(self.run_check(self.base), sha, "attribution line (message line 3)", hidden=[AI_COAUTHOR])

    def test_a_human_co_author_with_a_personal_address_fails(self):
        sha = self.repo.commit("A change\n\n" + HUMAN_COAUTHOR_PERSONAL)
        self.assert_fails(self.run_check(self.base), sha, "attribution line (message line 3)", hidden=[PERSONAL])

    def test_a_human_co_author_with_a_no_reply_address_passes(self):
        self.repo.commit("A change\n\n" + HUMAN_COAUTHOR_NOREPLY)
        self.assert_passes(self.run_check(self.base))

    def test_a_generated_with_line_fails(self):
        sha = self.repo.commit("A change\n\n" + GENERATED)
        self.assert_fails(self.run_check(self.base), sha, "attribution line (message line 3)")

    def test_generated_by_a_tool_inside_a_sentence_passes(self):
        self.repo.commit("Declare it once, with the code generated by the compiler")
        self.assert_passes(self.run_check(self.base))

    def test_a_heading_of_two_words_passes_and_a_trailer_with_a_hyphen_at_the_end_fails(self):
        self.repo.commit("Case runner: the steps keep their order\n\nSecond-lines: one more test here\n\nMore words.")
        sha = self.repo.commit("A change\n\nMore words.\n\nTested-" + "with: a laptop")
        code, out = self.run_check(self.base)
        self.assertEqual(code, 1, out)
        self.assertIn(f"commit {sha[:12]}: attribution line (message line 5)", out)
        self.assertEqual(out.count("attribution line"), 1, out)

    # Work item numbers, the tracker's address, paths of this computer, ids of the sessions' tooling.

    def test_a_tracker_code_in_the_message_fails(self):
        sha = self.repo.commit(f"Keep the list short ({TRACKER_CODE})")
        self.assert_fails(self.run_check(self.base), sha, "tracker code (message line 1)", hidden=[TRACKER_CODE])

    def test_a_tracker_code_in_an_added_line_fails(self):
        sha = self.repo.commit("A change", files={"notes.md": f"one\nsee {TRACKER_CODE_LOWER}\n"})
        self.assert_fails(self.run_check(self.base), sha, "tracker code (file 1, line 2)")

    def test_the_tracker_s_address_in_the_message_and_in_an_added_line_fails(self):
        first = self.repo.commit(f"A change\n\nSee {TRACKER_ADDRESS}")
        second = self.repo.commit("A change", files={"a.py": f"URL = '{TRACKER_ADDRESS}'\n"})
        code, out = self.run_check(self.base)
        self.assert_fails((code, out), first, "tracker address (message line 3)")
        self.assert_fails((code, out), second, "tracker address (file 1, line 1)")

    def test_a_home_folder_path_in_the_message_fails(self):
        sha = self.repo.commit(f"A change\n\nThe notes are in {HOME_PATH}")
        self.assert_fails(self.run_check(self.base), sha, "local path (message line 3)", hidden=[HOME_PATH])

    def test_a_folder_the_project_names_under_the_home_folder_passes_in_the_message(self):
        self.repo.commit("Keep the guard's file in ~/.dodam, one per user")
        self.assert_passes(self.run_check(self.base))

    def test_a_path_the_session_tools_leave_fails_in_an_added_line_and_in_the_message(self):
        for text in (TOOL_PATH, PROJECT_SLUG, WORKSPACE_PATH):
            with self.subTest(text=text):
                sha = self.repo.commit(f"Seen at {text}", files={"b.md": f"see {text}\n"})
                code, out = self.run_check(sha + "~1")
                self.assert_fails((code, out), sha, "local path (file 1, line 1)", hidden=[text])
                self.assert_fails((code, out), sha, "local path (message line 1)", hidden=[text])

    def test_a_temporary_folder_and_a_container_s_home_in_an_added_line_of_a_test_pass(self):
        self.repo.commit("A change", files={"test_x.py": "ROOT = '/tmp/x'\nHOME = '/home/agent'\n"})
        self.assert_passes(self.run_check(self.base))

    def test_an_id_of_the_session_tooling_fails_in_the_message_and_in_an_added_line(self):
        first = self.repo.commit(f"A change for {TOOLING_ID}")
        second = self.repo.commit("A change", files={"c.txt": f"{TASK_ID}\n"})
        code, out = self.run_check(self.base)
        self.assert_fails((code, out), first, "tooling id (message line 1)")
        self.assert_fails((code, out), second, "tooling id (file 1, line 1)")

    def test_each_rule_holds_in_the_path_of_an_empty_new_file(self):
        names = {f"notes/{TRACKER_CODE}.md": "tracker code", f"lin" "ear.app-notes/x.md": "tracker address",
                 f"x/{TASK_ID}.md": "tooling id", f"or" "ca/work" "spaces/x/y.md": "local path"}
        for name, prop in names.items():
            with self.subTest(prop=prop):
                sha = self.repo.commit("A change", files={name: ""})
                self.assert_fails(self.run_check(sha + "~1"), sha, f"{prop} (path 1)", hidden=[TRACKER_CODE, TASK_ID])

    def test_a_path_that_is_not_ascii_and_holds_no_line_break_has_its_lines_held_to_the_rules(self):
        sha = self.repo.commit("A file", files={"caf\u00e9-\u00fcber.txt": f"{TRACKER_CODE}\n"})
        self.assert_fails(self.run_check(self.base), sha, "tracker code (file 1, line 1)")

    def test_a_renamed_file_with_a_forbidden_line_is_named_by_its_number_in_a_commit_of_one_parent(self):
        self.repo.commit("Before", files={"m.txt": "one\ntwo\nthree\nfour\n"})
        start = self.repo.head()
        self.repo.git("mv", "m.txt", "z.txt")
        sha = self.repo.commit("Rename and change", files={"a.txt": "new\n",
                                                           "z.txt": f"one\n{TRACKER_CODE}\nthree\nfour\n"})
        self.assertEqual([line.split("\t")[0][:1] for line in self.repo.git(
            "diff-tree", "-r", "--no-commit-id", "--name-status", "-M", sha).splitlines()], ["A", "R"])
        self.assert_fails(self.run_check(start), sha, "tracker code (file 2, line 2)")

    def test_a_tracker_code_in_the_new_path_of_a_renamed_file_fails(self):
        self.repo.commit("A change", files={"plain.md": "some text that stays the same\n"})
        start = self.repo.head()
        self.repo.git("mv", "plain.md", f"{TRACKER_CODE}.md")
        sha = self.repo.commit("Rename", files={})
        self.assert_fails(self.run_check(start), sha, "tracker code (path 1)")

    # The private pattern.

    def test_the_private_pattern_in_the_message_fails_without_showing_the_text(self):
        sha = self.repo.commit(f"Thanks to {PRIVATE_WORD}")
        self.assert_fails(self.run_check(self.base, pattern=PRIVATE_PATTERN), sha,
                          "private pattern (message line 1)", hidden=[PRIVATE_WORD, PRIVATE_PATTERN])

    def test_the_private_pattern_in_an_added_line_and_in_a_path_fails_without_showing_either(self):
        sha = self.repo.commit("A change", files={"docs/where.md": f"text\n{PRIVATE_WORD.lower()}\n",
                                                  f"{PRIVATE_WORD}-notes.md": f"{TRACKER_CODE}\n"})
        code, out = self.run_check(self.base, pattern=PRIVATE_PATTERN)
        self.assert_fails((code, out), sha, "private pattern (file 2, line 2)",
                          hidden=[PRIVATE_WORD, PRIVATE_WORD.lower(), "where.md", TRACKER_CODE])
        self.assert_fails((code, out), sha, "private pattern (path 1)")
        self.assert_fails((code, out), sha, "tracker code (file 1, line 1)")

    def test_the_private_pattern_is_also_matched_on_the_text_brought_to_one_form(self):
        sha = self.repo.commit("Thanks to Zorb\u200blatt")
        self.assert_fails(self.run_check(self.base, pattern=PRIVATE_PATTERN), sha, "private pattern (message line 1)")

    def test_without_the_secret_and_while_it_is_not_expected_the_check_passes_with_a_notice(self):
        self.repo.commit("A change")
        code, out = self.run_check(self.base, pattern=None, expected=False)
        self.assertEqual(code, 0, out)
        self.assertIn("::notice", out)

    def test_without_the_secret_once_it_is_expected_the_check_fails_on_the_project_s_own_branches(self):
        self.repo.commit("A change")
        code, out = self.run_check(self.base, pattern="", expected=True, context="own")
        self.assertEqual(code, 1, out)
        self.assertIn("private pattern", out)

    def test_the_fork_s_secret_is_not_the_project_s_secret(self):
        # A run of the project's own branch reads its own secret only; the fork's secret has a name of its own.
        sha = self.repo.commit(f"Thanks to {PRIVATE_WORD}")
        self.assert_passes(self.run_check(sha + "~1", pattern=None, fork_pattern=PRIVATE_PATTERN))

    def test_a_private_pattern_that_is_no_regular_expression_fails_without_showing_it(self):
        self.repo.commit("A change")
        broken = "(unclosed" + "secretpart"
        code, out = self.run_check(self.base, pattern=broken)
        self.assertEqual(code, 1, out)
        self.assertNotIn("secretpart", out)

    # A branch judged by its own copy cannot loosen the settings it is judged by.

    def committed_settings(self, expected, exempt=None):
        path = self.repo.root / ".github" / "commit-check" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"exempt_through": exempt or self.base, "private_pattern_expected": expected,
                                    "fork_way_open": False, "outside_runs_held_since": None}))
        self.repo.git("add", "--", str(path))
        return self.repo.commit("Settings", files={}), path

    def run_with_settings(self, start, settings):
        args = [sys.executable, "-I", str(CHECK), "--repo", str(self.repo.root), "--from", start,
                "--head", self.repo.head(), "--settings", str(settings), "--context", "own",
                "--compare-settings", start, "--verified-shas", os.devnull]
        done = subprocess.run(args, capture_output=True, text=True,
                              env=clean_env({"COMMIT_CHECK_PRIVATE_PATTERN": PRIVATE_PATTERN}), timeout=120)
        return done.returncode, done.stdout + done.stderr

    def test_a_branch_that_says_the_secret_is_no_longer_expected_fails(self):
        main, path = self.committed_settings(True)
        self.committed_settings(False)
        code, out = self.run_with_settings(main, path)
        self.assertEqual(code, 1, out)
        self.assertIn("settings: the private pattern is expected on the range's start", out)

    def test_a_branch_that_moves_the_exempt_commit_fails(self):
        main, path = self.committed_settings(False)
        later = self.repo.commit("Later")
        self.committed_settings(False, exempt=later)
        code, out = self.run_with_settings(main, path)
        self.assertEqual(code, 1, out)
        self.assertIn("settings: the exempt commit differs from the range's start", out)

    def test_a_branch_that_starts_to_expect_the_secret_passes(self):
        main, path = self.committed_settings(False)
        self.committed_settings(True)
        self.assert_passes(self.run_with_settings(main, path))

    def test_a_start_without_settings_is_the_first_merge_and_passes(self):
        start = self.repo.head()
        _, path = self.committed_settings(False)
        self.assert_passes(self.run_with_settings(start, path))

    def test_settings_of_the_wrong_shape_fail_with_a_fixed_message(self):
        self.repo.commit("A change")
        shapes = ["[]", "{}", '{"exempt_through": "x", "private_pattern_expected": false, "fork_way_open": false, '
                  '"outside_runs_held_since": null}', json.dumps({"exempt_through": self.base,
                  "private_pattern_expected": "no", "fork_way_open": False, "outside_runs_held_since": None}),
                  json.dumps({"exempt_through": self.base, "private_pattern_expected": False, "fork_way_open": False,
                              "outside_runs_held_since": None, "more": 1}), "not json", ""]
        for shape in shapes:
            with self.subTest(shape=shape):
                path = self.dir / "odd.json"
                path.write_text(shape)
                args = [sys.executable, "-I", str(CHECK), "--repo", str(self.repo.root), "--from", self.base,
                        "--head", "HEAD", "--settings", str(path), "--context", "own", "--compare-settings", self.base]
                done = subprocess.run(args, capture_output=True, text=True, env=clean_env(), timeout=120)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn("::error::settings.json", done.stdout)
                self.assertNotIn("Traceback", done.stdout + done.stderr)

    # Merges, the exempt history and the range as a whole.

    def as_owner(self):
        return {"GIT_AUTHOR_NAME": OWN_LOGIN, "GIT_AUTHOR_EMAIL": OWN, "GIT_COMMITTER_NAME": OWN_LOGIN,
                "GIT_COMMITTER_EMAIL": OWN}

    def test_a_line_that_a_merge_adds_beyond_both_parents_fails(self):
        start = self.repo.head()
        self.repo.git("checkout", "-q", "-b", "side")
        self.repo.commit("Side", files={"s.txt": "side\n"})
        self.repo.git("checkout", "-q", "main")
        self.repo.commit("Main", files={"m.txt": "main\n"})
        self.repo.git("merge", "-q", "--no-ff", "--no-commit", "side", env=self.as_owner())
        (self.repo.root / "m.txt").write_text(f"main\n{TRACKER_CODE}\n")
        self.repo.git("add", "m.txt")
        self.repo.git("commit", "-q", "-m", "Merge side", env=self.as_owner())
        merge = self.repo.head()
        self.assert_fails(self.run_check(start), merge, "tracker code (file 1, line 2)")

    def test_a_merge_that_brings_back_a_line_or_a_path_from_the_exempt_history_fails(self):
        old = self.repo.commit("Old", files={"old.txt": f"{TRACKER_CODE}\n", f"notes/{TRACKER_CODE}.md": ""})
        self.repo.commit("Take the old things out", files={}, remove=["old.txt", f"notes/{TRACKER_CODE}.md"])
        base = self.repo.head()
        self.repo.git("checkout", "-q", "-b", "old-side", old)
        self.repo.git("checkout", "-q", "main")
        self.repo.git("merge", "-q", "--no-ff", "--no-commit", "-s", "ours", "old-side", env=self.as_owner())
        self.repo.git("checkout", "old-side", "--", "old.txt", f"notes/{TRACKER_CODE}.md")
        self.repo.git("commit", "-q", "-m", "Merge the old side", env=self.as_owner())
        merge = self.repo.head()
        path = self.dir / "settings2.json"
        path.write_text(json.dumps({"exempt_through": base, "private_pattern_expected": False, "fork_way_open": False,
                                    "outside_runs_held_since": None}))
        args = [sys.executable, "-I", str(CHECK), "--repo", str(self.repo.root), "--from", base, "--head", merge,
                "--settings", str(path), "--context", "own", "--compare-settings", base, "--verified-shas", os.devnull]
        done = subprocess.run(args, capture_output=True, text=True, env=clean_env(), timeout=120)
        out = done.stdout + done.stderr
        self.assertEqual(done.returncode, 1, out)
        self.assertIn("the range: tracker code (file 2, line 1)", out)
        self.assertIn("the range: tracker code (path 1)", out)

    def test_an_offending_commit_up_to_the_exempt_commit_is_not_checked(self):
        self.repo.commit(f"Old work ({TRACKER_CODE})", author=("someone", PERSONAL))
        exempt = self.repo.head()
        self.repo.commit("New work")
        path = self.dir / "settings3.json"
        path.write_text(json.dumps({"exempt_through": exempt, "private_pattern_expected": False,
                                    "fork_way_open": False, "outside_runs_held_since": None}))
        args = [sys.executable, "-I", str(CHECK), "--repo", str(self.repo.root), "--from", self.base, "--head",
                self.repo.head(), "--settings", str(path), "--context", "own", "--compare-settings", self.base,
                "--verified-shas", os.devnull]
        done = subprocess.run(args, capture_output=True, text=True, env=clean_env(), timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("1 commits checked", done.stdout)

    def test_an_exempt_commit_that_is_not_in_the_history_fails(self):
        self.repo.commit("A change")
        path = self.dir / "settings4.json"
        path.write_text(json.dumps({"exempt_through": "0" * 40, "private_pattern_expected": False,
                                    "fork_way_open": False, "outside_runs_held_since": None}))
        args = [sys.executable, "-I", str(CHECK), "--repo", str(self.repo.root), "--from", self.base, "--head",
                self.repo.head(), "--settings", str(path), "--context", "own", "--compare-settings", self.base]
        done = subprocess.run(args, capture_output=True, text=True, env=clean_env(), timeout=120)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("the exempt commit named in settings.json is not in this history", done.stdout)

    def github_merge(self, branch, title):
        """A merge commit in the shape GitHub makes it on main: the merger's no-reply address and display name as
        author, GitHub as committer, the pull request's number, branch and title in the message."""
        self.repo.git("checkout", "-q", "-b", branch)
        self.repo.commit(title)
        self.repo.git("checkout", "-q", "main")
        self.repo.commit("Meanwhile on main")
        before = self.repo.head()
        env = {"GIT_AUTHOR_NAME": "Someone-Made-Up", "GIT_AUTHOR_EMAIL": OWN,
               "GIT_COMMITTER_NAME": "GitHub", "GIT_COMMITTER_EMAIL": GITHUB}
        self.repo.git("merge", "-q", "--no-ff", "-m", f"Merge pull request #41 from SomeOrg/{branch}\n\n{title}",
                      branch, env=env)
        return before, self.repo.head()

    def test_main_s_run_on_a_merge_github_made_passes(self):
        before, merge = self.github_merge("commit-check", "Check every commit of a pull request")
        code, out = self.run_check(before, merge, verified=[merge], extra=["--require-commits"])
        self.assertEqual(code, 0, out)
        self.assertIn("2 commits checked", out)

    def test_main_s_run_on_a_merge_whose_branch_name_carries_a_tracker_code_fails(self):
        before, merge = self.github_merge(f"{TRACKER_CODE_LOWER}-notes", "Notes")
        self.assert_fails(self.run_check(before, merge, verified=[merge], extra=["--require-commits"]), merge,
                          "tracker code (message line 1)")

    def test_main_s_run_with_nothing_in_its_range_fails(self):
        self.repo.commit("A change")
        code, out = self.run_check(self.repo.head(), extra=["--require-commits"])
        self.assertEqual(code, 1, out)
        self.assertIn("no commit", out)

    def test_the_name_of_the_branch_a_push_went_to_is_checked(self):
        self.repo.commit("A change")
        code, out = self.run_check(self.base, extra=["--branch", f"{TRACKER_CODE_LOWER}-notes"])
        self.assertEqual(code, 1, out)
        self.assertIn("push: tracker code (branch name)", out)
        code, out = self.run_check(self.base, extra=["--branch", C.lower() + "/fix-the-notes"])
        self.assertIn("push: AI name (branch name)", out)

    # The pull request's title, description and branch name.

    def test_the_pull_request_s_title_description_and_branch_name_are_checked(self):
        self.repo.commit("A change")
        cases = [({"title": f"Fix ({TRACKER_CODE})", "body": ""}, "tracker code (pull request title)"),
                 ({"title": "Fix", "body": f"one\n{HOME_PATH}"}, "local path (pull request description line 2)"),
                 ({"title": "Fix", "body": GENERATED}, "attribution line (pull request description line 1)"),
                 ({"title": "Fix", "body": TRACKER_ADDRESS}, "tracker address (pull request description line 1)"),
                 ({"title": "Fix", "body": TASK_ID}, "tooling id (pull request description line 1)"),
                 ({"title": PRIVATE_WORD, "body": None}, "private pattern (pull request title)"),
                 ({"title": "Fix", "body": "", "head": {"ref": f"{TRACKER_CODE_LOWER}-notes"}},
                  "tracker code (pull request branch name)")]
        for pull, expected in cases:
            with self.subTest(expected=expected):
                code, out = self.run_check(self.base, pattern=PRIVATE_PATTERN,
                                           event={"pull_request": {"number": 7, **pull}})
                self.assertEqual(code, 1, out)
                self.assertIn(f"pull request: {expected}", out)
                self.assertNotIn(PRIVATE_WORD, out)

    def test_a_text_that_breaks_a_rule_fails_its_run_at_once(self):
        # No clock: nothing waits, nothing is read again. The way back is a new head.
        self.repo.commit("A change")
        code, out = self.run_check(self.base, event={"pull_request": {"number": 7, "title": f"Fix {TRACKER_CODE}",
                                                                      "body": ""}})
        self.assertEqual(code, 1, out)
        self.assertNotIn("waiting", out)

    def test_a_pull_request_with_no_commit_to_check_fails(self):
        code, out = self.run_check(self.base, self.base, event={"pull_request": {"number": 7, "title": "x", "body": ""}})
        self.assertEqual(code, 1, out)
        self.assertIn("no commit", out)

    def test_several_problems_are_all_named(self):
        first = self.repo.commit(f"One ({TRACKER_CODE})")
        second = self.repo.commit("Two", author=("someone", PERSONAL), committer=("someone", PERSONAL))
        code, out = self.run_check(self.base)
        self.assertEqual(code, 1, out)
        self.assertIn(f"commit {first[:12]}: tracker code", out)
        self.assertIn(f"commit {second[:12]}: author address", out)
        self.assertIn(f"commit {second[:12]}: committer address", out)

    def test_the_check_s_own_files_added_in_a_commit_do_not_trip_it(self):
        files = {f"x/{path.name}": path.read_text() for path in sorted(HERE.iterdir())
                 if path.suffix in (".py", ".json", ".md")}
        for name in ("pull-requests.yml", "commits.yml"):
            files[f"x/{name}"] = (HERE.parent / "workflows" / name).read_text()
        self.repo.commit("Add the check", files=files)
        self.assert_passes(self.run_check(self.base, pattern=PRIVATE_PATTERN))


class OutputTest(RepoTestCase):
    """What is printed is made by the check alone: never a text of its input."""

    def test_a_marker_in_every_field_of_the_input_is_never_printed(self):
        branch = f"{MARKER}-{TRACKER_CODE_LOWER}"
        self.repo.git("checkout", "-q", "-b", branch)
        sha = self.repo.commit(
            f"{MARKER} {TRACKER_CODE}\n\n{MARKER} {GENERATED}\n\nCo-" "authored-" f"by: {MARKER} <{PERSONAL}>",
            files={f"{MARKER}/{TRACKER_CODE}-{MARKER}.md": f"{MARKER} {TRACKER_CODE} {HOME_PATH} {MARKER}\n",
                   f"{MARKER}-{PRIVATE_WORD}.txt": f"{PRIVATE_WORD} {MARKER}\n+++ {MARKER} {TRACKER_CODE}\n"},
            author=(f"{MARKER} {C}", f"{MARKER}@example.org"), committer=(f"{MARKER}", f"{MARKER}@example.org"))
        event = {"pull_request": {"number": 7, "title": f"{MARKER} {TRACKER_CODE}",
                                  "body": f"{MARKER}\n{HOME_PATH}{MARKER}\n{GENERATED}", "head": {"ref": branch}}}
        code, out = self.run_check(self.base, sha, pattern=PRIVATE_PATTERN, event=event,
                                   extra=["--branch", branch])
        self.assertEqual(code, 1, out)
        self.assertGreater(out.count("\n"), 15, out)  # it did report, and at length
        for text in (MARKER, MARKER.lower(), PRIVATE_WORD, TRACKER_CODE, HOME_PATH, PERSONAL):
            self.assertNotIn(text, out)

    def test_a_marker_in_the_settings_or_in_an_argument_is_never_printed_and_nothing_is_traced_back(self):
        self.repo.commit("A change")
        odd_settings = self.dir / f"{MARKER}.json"
        odd_settings.write_text(json.dumps({"exempt_through": MARKER, "private_pattern_expected": False,
                                            "fork_way_open": False, "outside_runs_held_since": None}))
        calls = [["--settings", str(odd_settings), "--from", self.base, "--head", "HEAD", "--context", "own",
                  "--compare-settings", self.base],
                 ["--settings", str(self.dir / MARKER / "none.json"), "--from", self.base, "--head", "HEAD",
                  "--context", "own", "--compare-settings", self.base],
                 ["--settings", str(self.settings()), "--from", MARKER, "--head", "HEAD", "--context", "own",
                  "--compare-settings", self.base],
                 ["--settings", str(self.settings()), "--from", self.base, "--head", "HEAD", "--context", MARKER,
                  "--compare-settings", self.base],
                 ["--settings", str(self.settings()), "--from", self.base, "--head", "HEAD", "--context", "own",
                  "--compare-settings", MARKER],
                 ["--settings", str(self.settings()), "--from", self.base, "--head", "HEAD", "--context", "own",
                  "--compare-settings", self.base, f"--{MARKER}"],
                 ["--settings", str(self.settings()), "--from", self.base, "--head", "HEAD", "--context", "own",
                  "--compare-settings", self.base, "--event", str(self.dir / f"{MARKER}.event")]]
        (self.dir / f"{MARKER}.event").write_text(json.dumps({"pull_request": {"title": [MARKER]}}))
        for call in calls:
            with self.subTest(call=call):
                done = subprocess.run([sys.executable, "-I", str(CHECK), "--repo", str(self.repo.root), *call],
                                      capture_output=True, text=True, env=clean_env(), timeout=120)
                out = done.stdout + done.stderr
                self.assertNotEqual(done.returncode, 0, out)
                self.assertNotIn(MARKER, out)
                self.assertNotIn("Traceback", out)


class StructureTest(RepoTestCase):
    """The difference is read by its structure, and every line it adds is read as text."""

    def test_an_added_line_that_begins_like_a_header_of_the_format_is_still_checked(self):
        for start in ("+++ ", "++ ", "--- ", "-- ", "@@ -1 +1 @@ ", "@@@ -1 -1 +1 @@@ ", "diff --git a/x b/x ",
                      "index 0000000..1111111 ", "\\ No newline ", "new file mode 100644 ", "rename to "):
            with self.subTest(start=start):
                sha = self.repo.commit("A change", files={"a.txt": f"plain\n{start}{TRACKER_CODE}\n"})
                self.assert_fails(self.run_check(sha + "~1"), sha, "tracker code (file 1, line 2)")

    def test_a_file_an_attributes_file_keeps_from_comparison_is_read_all_the_same(self):
        sha = self.repo.commit("A change", files={".gitattributes": "* -diff\n*.txt binary\n",
                                                  "z.txt": f"one\n{TRACKER_CODE}\n"})
        self.assert_fails(self.run_check(self.base), sha, "tracker code (file 2, line 2)")

    def test_a_file_with_a_zero_byte_is_read_all_the_same(self):
        sha = self.repo.commit("A change", files={"cache.pyc": b"\x00\x0d\x0a" + TRACKER_CODE.encode() + b"\n"})
        self.assert_fails(self.run_check(self.base), sha, "tracker code (file 1, line 2)")

    def test_an_outside_diff_program_named_in_the_repository_s_settings_is_not_used(self):
        script = self.dir / "hide.sh"
        script.write_text("#!/bin/sh\nexit 0\n")
        script.chmod(0o755)
        self.repo.git("config", "diff.external", str(script))
        self.repo.git("config", "color.diff", "always")
        self.repo.git("config", "diff.x.textconv", str(script))
        sha = self.repo.commit("A change", files={".gitattributes": "*.txt diff=x\n", "z.txt": f"one\n{TRACKER_CODE}\n"})
        code, out = self.run_check(self.base)
        self.assert_fails((code, out), sha, "tracker code (file 2, line 2)")
        self.assertIn("the range: tracker code (file 2, line 2)", out)

    def test_every_rule_holds_inside_a_file_in_each_listed_encoding(self):
        samples = [(f"see {TRACKER_CODE} here", "tracker code"), (f"see {TRACKER_ADDRESS} here", "tracker address"),
                   (f"see {TASK_ID} here", "tooling id"), (f"see {HOME_PATH} here", "local path"),
                   (f"thanks to {PRIVATE_WORD} here", "private pattern"),
                   ("gener" "ated with " + C + " Code", "attribution line")]
        encodings = [("utf-16-le", b""), ("utf-16-le", b"\xff\xfe"), ("utf-16-be", b""), ("utf-16-be", b"\xfe\xff"),
                     ("utf-32-le", b""), ("utf-32-le", b"\xff\xfe\x00\x00"), ("utf-32-be", b""),
                     ("utf-32-be", b"\x00\x00\xfe\xff")]
        files, expected = {}, {}
        for rule_index, (text, prop) in enumerate(samples):
            for encoding_index, (codec, mark) in enumerate(encodings):
                for shift in range(4 if "32" in codec else 2):
                    name = f"f{rule_index}{encoding_index}{shift}.bin"
                    files[name] = b"\x89PNG\x00" + b"\x01" * shift + mark + text.encode(codec)
                    expected[name] = prop
            name = f"f{rule_index}z.bin"
            files[name] = b"\x00".join(text[i:i + 3].encode() for i in range(0, len(text), 3)) + b"\x00\xff"
            expected[name] = prop
        sha = self.repo.commit("Files in other encodings", files=files)
        code, out = self.run_check(self.base, pattern=PRIVATE_PATTERN)
        self.assertEqual(code, 1, out)
        for number, name in enumerate(sorted(files), 1):
            with self.subTest(name=name):
                self.assertRegex(out, rf"commit {sha[:12]}: {expected[name]} \(path {number}, read as ")
        self.assertNotIn(PRIVATE_WORD, out)

    def test_a_file_in_utf_16_that_is_also_valid_utf_8_is_read_in_utf_16_too(self):
        name = "\u0141ukasz"  # in UTF-16 its bytes are all below 128, so they are valid UTF-8 as well
        sha = self.repo.commit("A change", files={"z.bin": ("hello " + name + "\nagain " + name).encode("utf-16-le")})
        code, out = self.run_check(self.base, pattern="(?i)\u0142ukasz")
        self.assert_fails((code, out), sha, "private pattern (path 1, read as UTF-16LE from byte 0, line 1)")
        self.assertEqual(out.count(f"commit {sha[:12]}: private pattern (path 1, read as UTF-16LE from byte 0"), 1)

    def test_a_file_in_utf_16_with_no_zero_byte_is_read_in_utf_16(self):
        word = "\ubdc1\uafbb"  # two made-up syllables whose UTF-16 bytes hold no zero and are not UTF-8
        sha = self.repo.commit("A change", files={"z.bin": word.encode("utf-16-be")})
        self.assert_fails(self.run_check(self.base, pattern=word), sha, "private pattern (path 1, read as UTF-16BE")

    def test_the_order_of_files_does_not_follow_a_setting_of_the_calling_user(self):
        home = self.dir / "home"
        home.mkdir()
        (home / "order.txt").write_text("z.txt\n")
        (home / ".gitconfig").write_text(f"[diff]\n\torderFile = {home / 'order.txt'}\n")
        sha = self.repo.commit("A change", files={"a.txt": "plain\n", "z.txt": f"{TRACKER_CODE}\n"})
        code, out = self.run_check(self.base, env_extra={"HOME": str(home)})
        self.assert_fails((code, out), sha, "tracker code (file 2, line 1)")
        self.assertIn("the range: tracker code (file 2, line 1)", out)

    def test_a_merge_that_brings_back_a_file_in_another_encoding_from_the_exempt_history_fails(self):
        old = self.repo.commit("Old", files={"z.bin": f"see {TRACKER_CODE}".encode("utf-16-be")})
        self.repo.commit("Take it out", files={}, remove=["z.bin"])
        base = self.repo.head()
        self.repo.git("checkout", "-q", "-b", "old-side", old)
        self.repo.git("checkout", "-q", "main")
        owner = {"GIT_AUTHOR_NAME": OWN_LOGIN, "GIT_AUTHOR_EMAIL": OWN, "GIT_COMMITTER_NAME": OWN_LOGIN,
                 "GIT_COMMITTER_EMAIL": OWN}
        self.repo.git("merge", "-q", "--no-ff", "--no-commit", "-s", "ours", "old-side", env=owner)
        self.repo.git("checkout", "old-side", "--", "z.bin")
        self.repo.git("commit", "-q", "-m", "Merge the old side", env=owner)
        path = self.dir / "settings6.json"
        path.write_text(json.dumps({"exempt_through": base, "private_pattern_expected": False, "fork_way_open": False,
                                    "outside_runs_held_since": None}))
        done = subprocess.run([sys.executable, "-I", str(CHECK), "--repo", str(self.repo.root), "--from", base, "--head",
                               self.repo.head(), "--settings", str(path), "--context", "own", "--compare-settings", base,
                               "--verified-shas", os.devnull], capture_output=True, text=True, env=clean_env(), timeout=120)
        self.assertIn("the range: tracker code (path 1, read as UTF-16BE", done.stdout)

    def test_a_line_without_a_newline_at_the_end_is_checked(self):
        sha = self.repo.commit("A change", files={"a.txt": f"one\n{TRACKER_CODE}"})
        self.assert_fails(self.run_check(self.base), sha, "tracker code (file 1, line 2)")

    def test_lines_are_counted_by_the_hunks_lengths_across_several_hunks(self):
        self.repo.commit("A change", files={"a.txt": "".join(f"line {n}\n" for n in range(1, 21))})
        start = self.repo.head()
        text = "".join(f"line {n}\n" for n in range(1, 21)).replace("line 3\n", "line three\n")
        text = text.replace("line 15\n", f"{TRACKER_CODE}\nline 15\n")
        sha = self.repo.commit("Another change", files={"a.txt": text})
        self.assert_fails(self.run_check(start), sha, "tracker code (file 1, line 15)")


class SampleTest(RepoTestCase):
    """The inputs of the two looks at the first version, each with its result written out. One set of rules holds
    for every place; where a row passes, the reason is written beside it."""

    PROSE = [
        # (text, property or None)
        ("Co-Authored-By: " + C + " Opus 5.5 <noreply@anthrop" "ic.com>", "attribution line"),
        ("Co-Authored-By:" + C + " <noreply@anthrop" "ic.com>", "attribution line"),
        ("Co-authored-by : " + C + " <x@y.z>", "attribution line"),
        ("Co-authored by: " + C + " <noreply@anthrop" "ic.com>", "attribution line"),
        ("Co\u2013authored\u2013by: " + C + " <noreply@anthrop" "ic.com>", "attribution line"),
        ("Co-Authored-By\uff1a " + C + " <noreply@anthrop" "ic.com>", "attribution line"),
        ("Co-authored-by: Co" "pilot <175728472+Co" "pilot@users.noreply.github.com>", "attribution line"),
        ("Co-authored-by: some-ai-agent[bot] <158243242+some-ai-agent[bot]@users.noreply.github.com>", "attribution line"),
        ("Co-authored-by: " + C + "Bot <1+" + C.lower() + "bot@users.noreply.github.com>", "attribution line"),
        ("Co-" "authored-" "by: GPT-4o <" + OWN + ">", "attribution line"),
        ("Co-authored-by: " + C.lower() + "_code <" + OWN + ">", "attribution line"),
        ("Co-authored-by: " + C + "와 <" + OWN + ">", "attribution line"),
        ("Assisted-by: " + C + " <noreply@anthrop" "ic.com>", "attribution line"),
        ("Signed-off-by: A Person <" + OWN + ">", "attribution line"),
        ("Reviewed by: A Person", "attribution line"),
        ("Change-Id: I0123456789abcdef", "attribution line"),
        ("Model: some model", "attribution line"),
        ("Contact: a@b.example", "attribution line"),
        (GENERATED, "attribution line"),
        ("Gener" "ated with " + C + " Code", "attribution line"),
        ("Gener" "ated with GitHub Co" "pilot", "attribution line"),
        ("Gener" "ated with [**" + C + " Code**](https://x)", "attribution line"),
        ("Gener" "ated using " + C, "attribution line"),
        ("Gener" "ated-with: " + C + " Code", "attribution line"),
        ("Gener" "ated with the help of " + C, "attribution line"),
        ("Gener" "ated by an AI assistant", "attribution line"),
        ("Gener" "ated with Google Gem" "ini", "attribution line"),
        ("Gener" "ated with Google Anti" "gravity", "attribution line"),
        ("Gener" "ated by o3", "attribution line"),
        ("Gener" "ated with Wind" "surf", "attribution line"),
        (T + "-12", "tracker code"), (T.lower() + "-12", "tracker code"), ("Do" "d-12", "tracker code"),
        (T + " 12", "tracker code"), (T + "_12", "tracker code"), (T + "12", "tracker code"),
        ("[" + T + "-12]", "tracker code"), (T + "\u201112", "tracker code"), ("\uff24\uff2f\uff24-12", "tracker code"),
        ("fix_" + T.lower() + "-12", "tracker code"),
        ("https://lin" "ear.app/dodam/issue/x", "tracker address"), ("LIN" "EAR.APP/x", "tracker address"),
        ("/Us" "ers/someone/notes.md", "local path"),
        ("~/or" "ca/workspaces/dodam/review-x", "local path"),
        ("~/.cla" "ude/projects/-Us" "ers-someone-or" "ca-projects-dodam/memory/x.md", "local path"),
        ("~/.cla" "ude/plans/x.md", "local path"),
        ("~/.gem" "ini/antigravity-cli/brain/e255af7d/notes.md", "local path"),
        ("/priv" "ate/tmp/cla" "ude-501/x/scratchpad/a.txt", "local path"),
        ("/tm" "p/cla" "ude-501/x/a.txt", "local path"),
        ("$HOME/or" "ca/workspaces/dodam/x", "local path"),
        ("/va" "r/folders/ab/xyz123/T/tmp.txt", "local path"),
        ("C:\\Us" "ers\\someone\\x", "local path"),
        ("file:///Us" "ers/someone/x", "local path"),
        ("/mnt/c/Us" "ers/alice/dodam/README.md", "local path"),
        ("te" "rm_69feae12-f296-4431-8a08-fb5168b4978d", "tooling id"),
        ("ta" "sk_803e541ba577", "tooling id"), ("dispatch:c" "tx_0febe70c6bd9", "tooling id"),
        ("TA" "SK_803E541BA577", "tooling id"), ("w" "f_abc123def456", "tooling id"),
        ("my_ta" "sk_803e541ba577", "tooling id"),
        ("See conver" "sation://e255af7d-f4b3-47c3-be96-2e5d38a5f8c0", "tooling id"),
        # Passing rows, with their reasons.
        ("Case runner: the steps keep their order", None),  # a heading of two words is no trailer
        ("Declare it once, with the code generated by the compiler", None),  # not at the head of a line
        ("Keep the guard's file in ~/.dodam, one per user", None),  # a folder the project names
        ("058979d9-1b93-4869-a023-a6d75f6e35bf", None),  # a bare id: main's tests use made-up ids of this form
        (C.lower() + "/fix-the-thing", None),  # in prose; as a branch's name it is refused (below)
    ]
    LINES = [
        ("see " + T + "_17", "tracker code"),
        ("/Us" "ers/somebody/.gem" "ini/antigravity-cli/brain/abc/x.md", "local path"),
        ("/Us" "ers/somebody/work/dodam/notes.md", "local path"),
        (".cla" "ude/worktrees/feat-1/notes.md", "local path"),
        ("Gener" "ated with " + C + " Code", "attribution line"),
        ("/ho" "me/somebody/work/dodam/notes.md", None),  # main's tests name a container's home
        ("/tmp/x/y", None),  # main's isolation tests use the temporary folder
        (".cla" "ude/worktrees/", "local path"),  # an entry directly in a tool's own folder
        (".co" "dex/config.toml", "local path"), ("~/.or" "ca/logs/x.log", "local path"),
        ("~/.cla" "ude.json", "local path"), (".gem" "ini/oauth_creds", "local path"),
        ("~/.co" "dex/sessions/2026/11/27/rollout-1.jsonl", "local path"),
        ("Code written by " + C + " is reviewed by another company's model", None),  # the charter's words
    ]
    PATHS = [
        ("or" "ca/workspaces/dodam/notes.md", "local path"),
        ("private/tmp/cla" "ude-501/notes.md", "local path"),
        (".cla" "ude/settings.local.json", "local path"),
        (".cla" "ude/worktrees/x/a.txt", "local path"),
        (".gem" "ini/antigravity-cli/x.md", "local path"),
        ("docs/" + T + "-12.md", "tracker code"),
        ("docs/ta" "sk_803e541ba577.md", "tooling id"),
        ("docs/notes.md", None),
    ]
    BRANCHES = [
        (C.lower() + "/fix-the-thing", "AI name"),
        ("co" "dex/try-it", "AI name"),
        ("someone/" + T.lower() + "-12-fix-the-thing", "tracker code"),
        ("gem" "ini-on-orca", None),  # a branch about the project's own Gemini session, as on main
        ("commit-check", None),
        ("fix" + T + "-17", "tracker code"),  # split where a small letter meets a capital, as a person's name is
    ]

    def text_only(self, texts, pattern=None):
        event = self.dir / "text.json"
        event.write_text(json.dumps({"pull_request": {"number": 1, **texts}}))
        env = clean_env({"COMMIT_CHECK_PRIVATE_PATTERN": pattern} if pattern else None)
        done = subprocess.run([sys.executable, "-I", str(CHECK), "--settings", str(self.settings()), "--context", "own",
                               "--text-only", "--event", str(event)], capture_output=True, text=True, env=env,
                              timeout=120, cwd=self.dir)
        return done.returncode, done.stdout + done.stderr

    def test_every_prose_row_in_a_description(self):
        for text, prop in self.PROSE:
            with self.subTest(text=text):
                code, out = self.text_only({"title": "Plain", "body": f"Some words.\n\n{text}"})
                if prop is None:
                    self.assertEqual(code, 0, out)
                else:
                    self.assertEqual(code, 1, out)
                    self.assertIn(f"pull request: {prop} (pull request description line 3)", out)

    def test_every_prose_row_in_a_commit_message(self):
        expected = {}
        for text, prop in self.PROSE:
            expected[self.repo.commit(f"A plain subject\n\n{text}")] = prop
        code, out = self.run_check(self.base)
        for sha, prop in expected.items():
            with self.subTest(prop=prop, sha=sha):
                if prop is None:
                    self.assertNotIn(f"commit {sha[:12]}:", out)
                else:
                    self.assertIn(f"commit {sha[:12]}: {prop} (message line 3)", out)

    def test_every_line_row_in_an_added_line_and_every_path_row_in_a_path(self):
        lines = {f"f{index:02}.txt": f"see {text}\n" for index, (text, _) in enumerate(self.LINES)}
        sha = self.repo.commit("Lines", files=lines)
        code, out = self.run_check(self.base)
        for index, (text, prop) in enumerate(self.LINES):
            with self.subTest(text=text):
                if prop is None:
                    self.assertNotIn(f"(file {index + 1}, line 1)", out)
                else:
                    self.assertIn(f"commit {sha[:12]}: {prop} (file {index + 1}, line 1)", out)
        for text, prop in self.PATHS:
            with self.subTest(path=text):
                sha = self.repo.commit("A path", files={text: ""})
                code, out = self.run_check(sha + "~1")
                if prop is None:
                    self.assertEqual(code, 0, out)
                else:
                    self.assertIn(f"commit {sha[:12]}: {prop} (path 1)", out)

    def test_every_branch_row(self):
        for name, prop in self.BRANCHES:
            with self.subTest(name=name):
                code, out = self.text_only({"title": "Plain", "body": "", "head": {"ref": name}})
                if prop is None:
                    self.assertEqual(code, 0, out)
                else:
                    self.assertIn(f"pull request: {prop} (pull request branch name)", out)

    def test_the_text_check_before_publishing_needs_no_repository_and_holds_the_private_pattern(self):
        code, out = self.text_only({"title": f"Thanks to {PRIVATE_WORD}", "body": ""}, pattern=PRIVATE_PATTERN)
        self.assertEqual(code, 1, out)
        self.assertIn("pull request: private pattern (pull request title)", out)
        self.assertNotIn(PRIVATE_WORD, out)
        self.assertEqual(self.text_only({"title": "A plain title", "body": "Plain words."})[0], 0)


class ArgumentsTest(RepoTestCase):
    """No default decides: the context and the comparison of the settings are always given, and given once."""

    def call(self, *args):
        done = subprocess.run([sys.executable, "-I", str(CHECK), "--repo", str(self.repo.root), *args],
                              capture_output=True, text=True, env=clean_env(), timeout=120)
        return done.returncode, done.stdout + done.stderr

    def test_without_a_context_the_check_refuses_to_run(self):
        code, out = self.call("--settings", str(self.settings()), "--from", self.base, "--head", "HEAD",
                              "--compare-settings", self.base)
        self.assertEqual(code, 2, out)

    def test_a_context_that_no_workflow_has_is_refused(self):
        for context in ("fork", "fork-labeled", "", "OWN"):
            with self.subTest(context=context):
                code, out = self.call("--settings", str(self.settings()), "--from", self.base, "--head", "HEAD",
                                      "--context", context, "--compare-settings", self.base)
                self.assertEqual(code, 2, out)

    def test_without_the_comparison_of_the_settings_the_check_refuses_to_run(self):
        code, out = self.call("--settings", str(self.settings()), "--from", self.base, "--head", "HEAD",
                              "--context", "own")
        self.assertEqual(code, 1, out)
        self.assertIn("--compare-settings", out)

    def test_a_second_comparison_of_the_settings_is_refused(self):
        code, out = self.call("--settings", str(self.settings()), "--from", self.base, "--head", "HEAD",
                              "--context", "own", "--compare-settings", self.base, "--compare-settings", "HEAD")
        self.assertEqual(code, 2, out)

    def test_no_argument_makes_a_run_wait(self):
        for argument in ("--wait-for-text", "--poll"):
            with self.subTest(argument=argument):
                code, out = self.call("--settings", str(self.settings()), "--from", self.base, "--head", "HEAD",
                                      "--context", "own", "--compare-settings", self.base, argument, "5")
                self.assertEqual(code, 2, out)


class ForkWayTest(RepoTestCase):
    """The way for pull requests from forks is shut until settings.json opens it, after the owner has set the
    environment with a named reviewer, its own secret, and GitHub's setting that holds outside contributors' runs."""

    def fork_run(self, *, open_way, held="2026-11-27", environment=REVIEWED, message="A change", fork_pattern=None,
                 expected=False, pattern=None):
        sha = self.repo.commit(message)
        fake = self.fake({ENVIRONMENT_PATH: environment} if environment is not None else {})
        code, out = self.run_check(self.base, context="fork-approved", open_way=open_way, held=held,
                                   fork_pattern=fork_pattern, pattern=pattern, expected=expected,
                                   event={"pull_request": {"number": 7, "title": "Fix", "body": ""}},
                                   env_extra=fake.env)
        return sha, code, out, fake

    def test_while_the_way_is_shut_a_fork_s_run_is_told_so_judges_nothing_and_fails(self):
        sha, code, out, fake = self.fork_run(open_way=False, message=f"A change {TRACKER_CODE}")
        self.assertEqual(code, 1, out)
        self.assertIn("The way for pull requests from forks is not open yet", out)
        self.assertNotIn("commits checked", out)
        self.assertNotIn(sha[:12], out)
        self.assertEqual(fake.asked, [])

    def test_without_the_date_since_when_outside_runs_are_held_the_way_stays_shut(self):
        _, code, out, _ = self.fork_run(open_way=True, held=None)
        self.assertEqual(code, 1, out)
        self.assertIn("The way for pull requests from forks is not open yet", out)

    def test_an_open_way_with_an_environment_that_names_no_reviewer_judges_nothing(self):
        for environment in (UNREVIEWED, NOBODY, None):
            with self.subTest(environment=environment):
                sha, code, out, _ = self.fork_run(open_way=True, environment=environment,
                                                  message=f"A change {TRACKER_CODE}")
                self.assertEqual(code, 1, out)
                self.assertIn("does not wait for a named reviewer", out)
                self.assertNotIn(sha[:12], out)

    def test_an_open_way_judges_with_the_fork_s_own_secret_only(self):
        sha, code, out, _ = self.fork_run(open_way=True, message=f"Thanks to {FORK_WORD}",
                                          fork_pattern="(?i)quix" "otl", pattern="(?i)nothing-like-it")
        self.assertEqual(code, 1, out)
        self.assertIn(f"commit {sha[:12]}: private pattern (message line 1)", out)
        self.assertNotIn(FORK_WORD, out)
        sha, code, out, _ = self.fork_run(open_way=True, message=f"Thanks to {FORK_WORD}",
                                          fork_pattern=None, pattern="(?i)quix" "otl")
        self.assertEqual(code, 0, out)

    def test_an_open_way_fails_without_the_fork_s_secret_once_it_is_expected(self):
        _, code, out, _ = self.fork_run(open_way=True, expected=True, pattern=PRIVATE_PATTERN)
        self.assertEqual(code, 1, out)
        self.assertIn("private pattern", out)

    def main_push(self, *, open_way, held="2026-11-27", environment=REVIEWED, repository_secret="false"):
        self.repo.commit("A change")
        before = self.base
        fake = self.fake({ENVIRONMENT_PATH: environment} if environment is not None else {})
        return self.run_check(before, open_way=open_way, held=held, extra=["--require-commits", "--check-fork-way"],
                              env_extra={**fake.env, "FORK_SECRET_AT_REPOSITORY_LEVEL": repository_secret})

    def test_main_s_push_passes_while_the_way_is_shut(self):
        self.assert_passes(self.main_push(open_way=False, environment=None))

    def test_main_s_push_passes_when_the_way_is_open_and_everything_a_token_can_read_is_set(self):
        self.assert_passes(self.main_push(open_way=True))

    def test_main_s_push_turns_red_when_the_way_is_open_and_something_is_missing(self):
        cases = [dict(environment=None), dict(environment=UNREVIEWED), dict(environment=NOBODY),
                 dict(held=None)]
        for case in cases:
            with self.subTest(case=case):
                self.tearDown_repo()
                code, out = self.main_push(open_way=True, **case)
                self.assertEqual(code, 1, out)
                self.assertIn("the way for forks is open", out)

    def test_a_fork_s_secret_at_the_repository_s_level_turns_every_own_run_red_open_or_shut(self):
        for open_way in (False, True):
            with self.subTest(open_way=open_way):
                self.tearDown_repo()
                code, out = self.main_push(open_way=open_way, repository_secret="true")
                self.assertEqual(code, 1, out)
                self.assertIn("the fork's secret is a secret of the whole repository", out)

    def gate(self, *, open_way, held="2026-11-27", environment=REVIEWED):
        fake = self.fake({ENVIRONMENT_PATH: environment} if environment is not None else {})
        outputs = self.dir / "outputs.txt"
        outputs.write_text("")
        code, out = self.call_gate(open_way, held, {**fake.env, "GITHUB_OUTPUT": str(outputs)})
        return code, out, outputs.read_text(), fake

    def call_gate(self, open_way, held, env):
        done = subprocess.run([sys.executable, "-I", str(CHECK), "--fork-way-gate", "--context", "fork-approved",
                               "--settings", str(self.settings(open_way=open_way, held=held))],
                              capture_output=True, text=True, env=clean_env(env), timeout=120, cwd=self.dir)
        return done.returncode, done.stdout + done.stderr

    def test_the_first_job_of_a_fork_s_run_fails_while_the_way_is_shut_and_asks_nothing(self):
        for open_way, held in ((False, "2026-11-27"), (True, None)):
            with self.subTest(open_way=open_way, held=held):
                code, out, outputs, fake = self.gate(open_way=open_way, held=held)
                self.assertEqual(code, 1, out)
                self.assertIn("The way for pull requests from forks is not open yet", out)
                self.assertEqual(outputs, "")
                self.assertEqual(fake.asked, [])

    def test_the_first_job_of_a_fork_s_run_fails_when_no_reviewer_is_named_or_it_cannot_tell(self):
        for environment in (UNREVIEWED, NOBODY, None):
            with self.subTest(environment=environment):
                code, out, outputs, _ = self.gate(open_way=True, environment=environment)
                self.assertEqual(code, 1, out)
                self.assertIn("does not wait for a named reviewer", out)
                self.assertEqual(outputs, "")

    def test_the_first_job_of_a_fork_s_run_says_open_only_when_the_way_is_open_and_a_reviewer_is_named(self):
        code, out, outputs, _ = self.gate(open_way=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(outputs, "open=true\n")
        self.assertIn("The way for pull requests from forks is open and the environment names a reviewer.", out)

    def test_the_first_job_s_question_is_refused_outside_a_fork_s_run(self):
        done = subprocess.run([sys.executable, "-I", str(CHECK), "--fork-way-gate", "--context", "own",
                               "--settings", str(self.settings(open_way=True))],
                              capture_output=True, text=True, env=clean_env(), timeout=120, cwd=self.dir)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("--fork-way-gate is for a fork's run", done.stdout)

    def test_the_fork_s_secret_at_the_repository_s_level_is_asked_only_where_the_workflow_asks(self):
        self.repo.commit("A change")
        self.assert_passes(self.run_check(self.base, env_extra={"FORK_SECRET_AT_REPOSITORY_LEVEL": "true"}))

    def tearDown_repo(self):
        self.repo = Repo(Path(tempfile.mkdtemp(dir=self.dir)) / "repo")
        self.base = self.repo.commit("The base commit")


class MergeTest(RepoTestCase):
    """What a merge on main will carry is held to the rules before the merge: the displayed name of the account that
    merges, and the first line of the merge's message; and a red main can be left by a repair on top of it."""

    def merged_main(self, author=("Someone-Made-Up", OWN)):
        """A main whose last merge GitHub made, with the merging account's no-reply address as its author."""
        self.repo.git("checkout", "-q", "-b", "side")
        self.repo.commit("Side work")
        self.repo.git("checkout", "-q", "main")
        env = {"GIT_AUTHOR_NAME": author[0], "GIT_AUTHOR_EMAIL": author[1],
               "GIT_COMMITTER_NAME": "GitHub", "GIT_COMMITTER_EMAIL": GITHUB}
        self.repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #1 from SomeOrg/side\n\nSide work", "side",
                      env=env)
        return self.repo.head()

    def preview(self, user_answer, *, actor=None, actor_answer=None, pattern=None):
        start = self.merged_main()
        self.repo.commit("A change")
        answers = {f"/users/{OWN_LOGIN}": user_answer}
        if actor:
            answers[f"/users/{actor}"] = actor_answer
        fake = self.fake(answers)
        self.last_fake = fake
        env = dict(fake.env)
        if actor:
            env["GITHUB_ACTOR"] = actor
        return self.run_check(start, pattern=pattern, extra=["--build-merge"], event=OWN_EVENT, env_extra=env)

    def test_a_name_that_equals_its_login_but_for_case_is_spared_the_private_pattern_whole_or_not_at_all(self):
        self.repo.commit("A change", author=("Someone-Made-Up", OWN), committer=(OWN_LOGIN.upper(), OWN))
        self.assert_passes(self.run_check(self.base, pattern="(?i)someone-made-" "up"))
        sha = self.repo.commit("Another", author=("Someone-Made-Up Junior", OWN), committer=(OWN_LOGIN, OWN))
        self.assert_fails(self.run_check(sha + "~1", pattern="(?i)someone-made-" "up"), sha, "author name")

    def test_the_displayed_name_github_will_write_on_the_merge_commit_is_read_ahead(self):
        for answer, expected in (({"login": OWN_LOGIN, "id": 1234567, "name": None}, 0), ({"login": OWN_LOGIN, "id": 1234567, "name": ""}, 0),
                                 ({"login": OWN_LOGIN, "id": 1234567, "name": "SOMEONE-made-up"}, 0),
                                 ({"login": OWN_LOGIN, "id": 1234567, "name": "Some Real Person"}, 1),
                                 ({"login": OWN_LOGIN, "id": 1234567, "name": C}, 1), (404, 1)):
            with self.subTest(answer=answer):
                self.tearDown_repo()
                code, out = self.preview(answer)
                self.assertEqual(code, expected, out)
                if expected:
                    self.assertRegex(out, BUILT_AUTHOR_NAME + "|merge commit: author name|" + SILENT)
                    self.assertNotIn("Some Real Person", out)

    def test_a_displayed_name_github_does_not_answer_fails_after_every_try(self):
        start = self.merged_main()
        self.repo.commit("A change")
        fake = self.fake({f"/users/{OWN_LOGIN}": 502})
        check = load("check.py")
        event = self.dir / "event-silent.json"
        event.write_text(json.dumps(OWN_EVENT))
        args = ["--repo", str(self.repo.root), "--from", start, "--head", "HEAD", "--settings", str(self.settings()),
                "--context", "own", "--compare-settings", start, "--verified-shas", os.devnull, "--build-merge",
                "--event", str(event)]
        code, out = in_process(check.main, args, fake.env, check)
        self.assertEqual(code, 1, out)
        self.assertIn(SILENT, out)
        self.assertEqual(fake.asked.count(f"/users/{OWN_LOGIN}"), 5)

    def test_the_displayed_name_is_held_to_the_private_pattern_too(self):
        code, out = self.preview({"login": OWN_LOGIN, "id": 1234567, "name": OWN_LOGIN.upper() + " " + PRIVATE_WORD},
                                 pattern=PRIVATE_PATTERN)
        self.assertEqual(code, 1, out)
        self.assertNotIn(PRIVATE_WORD, out)

    def test_the_account_that_pushed_is_read_ahead_as_well_when_it_is_another(self):
        code, out = self.preview({"login": OWN_LOGIN, "id": 1234567, "name": None}, actor="another-made-up",
                                 actor_answer={"login": "another-made-up", "id": 7654321, "name": C + " Code"})
        self.assertEqual(code, 1, out)
        self.assertRegex(out, BUILT_AUTHOR_NAME)

    def test_on_a_fork_s_run_only_the_name_of_whoever_merges_is_read_ahead(self):
        # On a fork's run the account that pushed is the outside contributor, who never makes the merge commit.
        start = self.merged_main()
        self.repo.commit("A change")
        fake = self.fake({ENVIRONMENT_PATH: REVIEWED, f"/users/{OWN_LOGIN}": {"login": OWN_LOGIN, "id": 1234567, "name": None},
                          "/users/an-outside-person": {"login": "an-outside-person", "id": 1234567, "name": "Quite Another Name"}})
        code, out = self.run_check(start, context="fork-approved", open_way=True, extra=["--build-merge"],
                                   event={"pull_request": {"number": 7, "title": "Fix", "body": ""}},
                                   env_extra={**fake.env, "GITHUB_ACTOR": "an-outside-person"})
        self.assertEqual(code, 0, out)
        self.assertIn(f"/users/{OWN_LOGIN}", fake.asked)
        self.assertNotIn("/users/an-outside-person", fake.asked)

    def test_only_a_merge_github_made_with_a_no_reply_author_names_the_merging_account(self):
        self.merged_main()
        self.repo.git("checkout", "-q", "-b", "later")
        self.repo.commit("Later work")
        self.repo.git("checkout", "-q", "main")
        self.repo.git("merge", "-q", "--no-ff", "-m", "Merge a local branch", "later",
                      env={"GIT_AUTHOR_NAME": "another-made-up", "GIT_AUTHOR_EMAIL": OLD_STYLE,
                           "GIT_COMMITTER_NAME": "another-made-up", "GIT_COMMITTER_EMAIL": OLD_STYLE})
        self.repo.git("checkout", "-q", "-b", "side2")
        self.repo.commit("Side two")
        self.repo.git("checkout", "-q", "main")
        self.repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #3 from SomeOrg/side2", "side2",
                      env={"GIT_AUTHOR_NAME": "someone", "GIT_AUTHOR_EMAIL": PERSONAL, "GIT_COMMITTER_NAME": "GitHub",
                           "GIT_COMMITTER_EMAIL": GITHUB})
        start = self.repo.head()
        self.repo.commit("A change")
        fake = self.fake({f"/users/{OWN_LOGIN}": {"login": OWN_LOGIN, "id": 1234567, "name": None}})
        code, out = self.run_check(start, extra=["--build-merge"], event=OWN_EVENT, env_extra=fake.env)
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.asked, [f"/users/{OWN_LOGIN}"])

    def test_only_main_s_own_merges_name_the_merging_account(self):
        # Only main's first parents, and on them only the last merge GitHub signed. Each commit has a time of its own:
        # the merge GitHub made inside a branch that main merged later, by another account, is the newest of all, and
        # an older merge of GitHub's on main's own line was made by a third account.
        def at(seconds, name=OWN_LOGIN, address=OWN, committer=None):
            stamp = f"{1800000000 + seconds} +0000"
            return {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": address, "GIT_COMMITTER_NAME": committer or name,
                    "GIT_COMMITTER_EMAIL": GITHUB if committer else address, "GIT_AUTHOR_DATE": stamp,
                    "GIT_COMMITTER_DATE": stamp}

        def work(branch, seconds, back="main"):
            self.repo.git("checkout", "-q", "-b", branch)
            (self.repo.root / f"{branch}.txt").write_text(f"{branch}\n")
            self.repo.git("add", f"{branch}.txt")
            self.repo.git("commit", "-q", "-m", f"Work on {branch}", env=at(seconds))
            self.repo.git("checkout", "-q", back)
        work("first", 1)
        self.repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #1 from SomeOrg/first", "first",
                      env=at(2, "third-made-up", "888+third-made-up@users.noreply.github.com", "GitHub"))
        work("second", 3)
        self.repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #2 from SomeOrg/second", "second",
                      env=at(4, "Someone-Made-Up", OWN, "GitHub"))
        self.repo.git("checkout", "-q", "-b", "outer")
        work("inner", 5, back="outer")
        self.repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #3 from SomeOrg/inner", "inner",
                      env=at(9, "another-made-up", "999+another-made-up@users.noreply.github.com", "GitHub"))
        self.repo.git("checkout", "-q", "main")
        self.repo.git("merge", "-q", "--no-ff", "-m", "Merge the outer branch", "outer", env=at(7))
        tip = self.repo.head()
        self.repo.commit("A change")
        fake = self.fake({f"/users/{OWN_LOGIN}": {"login": OWN_LOGIN, "id": 1234567, "name": None},
                          "/users/another-made-up": {"login": "another-made-up", "id": 999, "name": None},
                          "/users/third-made-up": {"login": "third-made-up", "id": 888, "name": None}})
        code, out = self.run_check(tip, extra=["--build-merge"], event=OWN_EVENT, env_extra=fake.env)
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.asked, [f"/users/{OWN_LOGIN}"])

    def test_the_account_that_pushed_is_not_asked_twice_when_it_is_the_merging_one(self):
        code, out = self.preview({"login": OWN_LOGIN, "id": 1234567, "name": None}, actor=OWN_LOGIN.upper(),
                                 actor_answer={"login": OWN_LOGIN, "id": 1234567, "name": None})
        self.assertEqual(code, 0, out)
        self.assertEqual(self.last_fake.asked, [f"/users/{OWN_LOGIN}"])

    def test_a_displayed_name_that_is_not_text_cannot_be_read(self):
        start = self.merged_main()
        self.repo.commit("A change")
        fake = self.fake({f"/users/{OWN_LOGIN}": {"login": OWN_LOGIN, "id": 1234567, "name": 5}})
        code, out = self.run_quietly(start, event=OWN_EVENT, extra=["--build-merge"], env=fake.env)
        self.assertEqual(code, 1, out)
        self.assertIn(SILENT, out)  # an answer not of GitHub's shape is no answer

    def test_a_merging_account_named_like_a_tool_is_refused_even_by_its_own_login(self):
        start = self.merged_main(author=("Co" "pilot", "175728472+Co" "pilot@users.noreply.github.com"))
        self.repo.commit("A change")
        fake = self.fake({"/users/Co" "pilot": {"login": "Co" "pilot", "id": 175728472, "name": "Co" "pilot"}})
        code, out = self.run_check(start, extra=["--build-merge"], event=OWN_EVENT, env_extra=fake.env)
        self.assertEqual(code, 1, out)
        self.assertRegex(out, BUILT_AUTHOR_NAME)

    def test_without_a_merge_on_main_and_without_an_account_nothing_is_asked(self):
        self.repo.commit("A change")
        fake = self.fake({})
        code, out = self.run_check(self.base, extra=["--build-merge"], event=OWN_EVENT, env_extra=fake.env)
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.asked, [])

    def test_the_first_line_of_the_merge_s_message_is_held_to_the_rules_for_a_fork(self):
        self.repo.commit("A change")
        fork = {"pull_request": {"number": 7, "title": "Fix", "body": "",
                                 "head": {"ref": "fix", "repo": {"owner": {"login": T.lower() + "-12"}}}},
                "repository": {"owner": {"login": "SomeOrg"}}}
        code, out = self.run_check(self.base, event=fork)
        self.assertEqual(code, 1, out)
        self.assertIn("merge commit: tracker code (message line 1)", out)
        own = {"pull_request": {"number": 7, "title": "Fix", "body": "",
                                "head": {"ref": "fix", "repo": {"owner": {"login": "someorg"}}}},
               "repository": {"owner": {"login": "SomeOrg"}}}
        self.assert_passes(self.run_check(self.base, event=own))

    def test_a_red_merge_on_main_is_left_by_a_repair_on_top_of_it(self):
        # A merge commit with a personal address turns main's push red; a repair branch from it passes its own
        # push, and the hand merge of the repair passes main's next push, with the exempt commit where it was.
        self.repo.git("checkout", "-q", "-b", "side")
        self.repo.commit("Side work")
        self.repo.git("checkout", "-q", "main")
        before = self.repo.head()
        env = {"GIT_AUTHOR_NAME": "someone", "GIT_AUTHOR_EMAIL": PERSONAL,
               "GIT_COMMITTER_NAME": "GitHub", "GIT_COMMITTER_EMAIL": GITHUB}
        self.repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #2 from SomeOrg/side", "side", env=env)
        red = self.repo.head()
        self.assert_fails(self.run_check(before, red, verified=[red], extra=["--require-commits"]), red,
                          "author address")
        self.repo.git("checkout", "-q", "-b", "repair")
        repair = self.repo.commit("Say what happened at the red merge")
        self.assert_passes(self.run_check(red, repair))
        self.repo.git("checkout", "-q", "main")
        self.repo.git("merge", "-q", "--no-ff", "-m", "Merge the repair", "repair",
                      env={"GIT_AUTHOR_NAME": OWN_LOGIN, "GIT_AUTHOR_EMAIL": OWN, "GIT_COMMITTER_NAME": OWN_LOGIN,
                           "GIT_COMMITTER_EMAIL": OWN})
        self.assert_passes(self.run_check(red, self.repo.head(), extra=["--require-commits"]))

    def tearDown_repo(self):
        self.repo = Repo(Path(tempfile.mkdtemp(dir=self.dir)) / "repo")
        self.base = self.repo.commit("The base commit")


class ForkPathsCase(unittest.TestCase):
    """Runs the check of a fork's paths against a made-up GitHub."""

    def run_paths(self, files, *, pull=None, tasks=None, extra_answers=None, quick=False):
        pull = pull or {"number": 7, "changed_files": len(files), "draft": False, "base": {"ref": "main"}}
        answers = {"/repos/made-up/repo/pulls/7": pull,
                   "/repos/made-up/repo/pulls/7/files?per_page=100&page=1": files,
                   "/repos/made-up/repo/contents/bench/tasks?ref=" + "a" * 40: tasks or [],
                   "/repos/made-up/repo/contents/bench/tasks?ref=main": tasks or [],
                   "/repos/made-up/repo/contents/bench/tests?ref=main": [{"name": "test_judge.py", "type": "file"}]}
        answers.update(extra_answers or {})
        fake = FakeGitHub(answers)
        self.addCleanup(fake.close)
        if quick:
            # In this process, with no wait between the tries, for answers that fail on purpose.
            paths = load("fork_paths.py")
            return in_process(paths.main, ["--number", "7", "--base-sha", "a" * 40], fake.env, paths.check)
        done = subprocess.run([sys.executable, "-I", str(FORK_PATHS), "--number", "7", "--base-sha", "a" * 40],
                              capture_output=True, text=True, env=clean_env(fake.env), timeout=120)
        return done.returncode, done.stdout + done.stderr

    def entry(self, name, status="modified"):
        return {"filename": name, "status": status}


class ForkPathsTest(ForkPathsCase):
    """The job of main's copy that fails a fork's pull request at once when it touches a closed path. The closed
    paths are the desk's tool's; these tests only show that the job asks it and acts on its verdict."""

    def test_a_change_of_a_workflow_fails_at_once(self):
        code, out = self.run_paths([self.entry(".github/workflows/ci.yml")])
        self.assertEqual(code, 1, out)
        self.assertIn(".github/", out)

    def test_a_change_of_an_existing_test_fails(self):
        code, out = self.run_paths([self.entry("bench/tests/test_judge.py")])
        self.assertEqual(code, 1, out)

    def test_a_change_of_the_page_s_text_only_passes(self):
        code, out = self.run_paths([self.entry("tools/site/strings/en.json")])
        self.assertEqual(code, 0, out)

    def test_a_new_test_passes(self):
        code, out = self.run_paths([self.entry("bench/tests/test_" + "brand_new.py", "added")])
        self.assertEqual(code, 0, out)

    def test_a_list_of_paths_that_cannot_be_read_completely_fails(self):
        code, out = self.run_paths([self.entry("README.md")],
                                   pull={"number": 7, "changed_files": 5, "draft": False, "base": {"ref": "main"}})
        self.assertEqual(code, 1, out)
        code, out = self.run_paths([], extra_answers={"/repos/made-up/repo/pulls/7": 502}, quick=True)
        self.assertEqual(code, 1, out)

    def test_it_prints_no_path_of_the_pull_request(self):
        code, out = self.run_paths([self.entry(f".github/{MARKER}.yml"), self.entry(f"{MARKER}.md")])
        self.assertEqual(code, 1, out)
        self.assertNotIn(MARKER, out)


def in_process(main, argv, env, check_module):
    """Calls a script's main in this process with the given environment and no wait between the tries of GitHub's API;
    returns its exit code and what it printed."""
    import contextlib
    import io
    printed = io.StringIO()
    saved = {key: os.environ.get(key) for key in env}
    sleep = check_module.time.sleep
    os.environ.update(env)
    check_module.time.sleep = lambda seconds: None
    try:
        with contextlib.redirect_stdout(printed):
            try:
                code = main(argv)
            except SystemExit as stop:  # a parser that refuses the call: an outcome the test's assertion reads
                code = stop.code
    finally:
        check_module.time.sleep = sleep
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    return code, printed.getvalue()


def raised(call):
    """What a call raised, or None: so that a test of a refusal fails on its assertion whatever is raised instead."""
    try:
        call()
    except Exception as error:  # noqa: BLE001
        return error
    return None


def load(name):
    """A module of the check, loaded in this process for tests that call it directly."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), HERE / name)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(HERE))
    spec.loader.exec_module(module)
    return module


class RowsTest(RepoTestCase):
    """One row for every part of every rule, written out, each in a line of its own of one description."""

    def described(self, rows, pattern=None):
        body = "\n".join(text for text, _ in rows)
        event = self.dir / "rows.json"
        event.write_text(json.dumps({"pull_request": {"number": 1, "title": "Plain", "body": body}}))
        env = clean_env({"COMMIT_CHECK_PRIVATE_PATTERN": pattern} if pattern else None)
        done = subprocess.run([sys.executable, "-I", str(CHECK), "--settings", str(self.settings()), "--context", "own",
                               "--text-only", "--event", str(event)], capture_output=True, text=True, env=env,
                              timeout=120, cwd=self.dir)
        out = done.stdout + done.stderr
        for number, (text, prop) in enumerate(rows, 1):
            with self.subTest(text=text):
                if prop is None:
                    self.assertNotIn(f"(pull request description line {number})", out)
                else:
                    self.assertIn(f"pull request: {prop} (pull request description line {number})", out)

    def test_every_tool_s_name_as_a_co_author(self):
        names = ["Cl" "aude", "Anthrop" "ic", "Open" "AI", "Chat" "GPT", "GPT-4", "Co" "dex", "Gem" "ini", "Ba" "rd",
                 "Co" "pilot", "Cur" "sor", "Dev" "in", "Anti" "gravity", "Ll" "ama", "Mis" "tral", "Deep" "Seek",
                 "Gr" "ok", "Wind" "surf", "Ai" "der", "Cl" "ine", "Qw" "en", "Tab" "nine", "Code" "ium",
                 "Code" "Whisperer", "Ju" "les", "Perple" "xity", "o" "1", "o" "3", "o4-mini", "helper-b" "ot",
                 "chat" "gpt", "open" "ai", "deep" "seek"]
        rows = [("Co-" "authored-" f"by: {name} <{OWN}>", "attribution line") for name in names]
        self.described(rows + [("Co-" "authored-" f"by: A Person <{OWN}>", None)])

    def test_every_word_of_attribution_as_a_key(self):
        words = ["Author", "Authors", "Committer", "Agent", "Model", "Models", "Tool", "Tools", "Assistant", "Assistants",
                 "Bot", "Bots", "AI", "LLM", "Generator", "Generated", "Assisted", "Credit", "Credits", "Via", "Coauthor",
                 "Coauthors"]
        self.described([(f"{word}: something", "attribution line") for word in words]
                       + [("Contact: a" "@" "b.example", "attribution line"), ("Note: something", None)])

    def test_every_way_of_saying_how_a_text_was_made(self):
        rows = [("Co-auth" "ored with " + C, "attribution line"), ("Coauth" "ored by " + C, "attribution line"),
                ("Assi" "sted by " + C, "attribution line"), ("Auth" "ored by " + C, "attribution line"),
                ("Writ" "ten with " + C, "attribution line"), ("Draf" "ted with " + C, "attribution line"),
                ("Produ" "ced using " + C, "attribution line"), ("Gener" "ated via " + C, "attribution line"),
                ("Gener" "ated through " + C, "attribution line"), ("Gener" "ated by " + C, "attribution line"),
                ("\N{ROBOT FACE} done", "attribution line"), ("Change id: I0123", "attribution line"),
                ("Co-" "authored-" "by: A Person", "attribution line"), ("Written for the owner's eyes", None),
                ("Ma" "de with " + C + " Code", "attribution line"), ("Crea" "ted with " + C + " Code", "attribution line"),
                ("Bu" "ilt with Co" "dex", "attribution line"), ("Prepa" "red by " + C, "attribution line"),
                ("Implemen" "ted by Co" "dex", "attribution line"), ("With help from " + C + " Code", "attribution line"),
                ("With the help of " + C, "attribution line"), ("AI-gener" "ated.", "attribution line"),
                ("AI-assi" "sted", "attribution line")]
        self.described(rows)

    def test_every_id_of_the_sessions_tooling(self):
        rows = [("te" "rm_0123abcd", "tooling id"), ("ta" "sk_0123abcd", "tooling id"), ("c" "tx_0123abcd", "tooling id"),
                ("dis" "patch_0123abcd", "tooling id"), ("ms" "g_0123abcd", "tooling id"), ("w" "f_0123abcd", "tooling id"),
                ("conver" "sation://x", "tooling id"), ("terms_and_conditions", None)]
        self.described(rows)

    def test_every_part_of_a_path_of_the_sessions_computer(self):
        rows = [("/Us" "ers/x/y", "local path"), (".cla" "ude/plans/x.md", "local path"), (".gem" "ini/x/y", "local path"),
                ("or" "ca/work" "spaces/x", "local path"), ("or" "ca/proj" "ects/x", "local path"),
                ("cla" "ude-501/x", "local path"), ("/va" "r/folders/ab/x", "local path"),
                ("-us" "ers-x-or" "ca-", "local path"), ("/Us" "ers/Shared/x", None)]
        self.described(rows)

    def test_every_form_of_a_dash_and_a_space_is_brought_to_one_form(self):
        rows = [(T + "\t12", "tracker code"), (T + "\u168012", "tracker code"), (T + "\u221212", "tracker code"),
                (T + "\u201312", "tracker code")]
        self.described(rows)

    def test_the_private_pattern_is_matched_on_the_text_as_written_too_and_in_either_case(self):
        # The copy makes the en dash a hyphen; the text as written keeps it. Letter case never matters.
        # The text as written: a pattern anchored at a line's start meets a line that the copy would not change.
        self.described([("Zorb" "latt at the start", "private pattern"), ("zorb" "latt at the start", "private pattern"),
                        ("Thanks to Zorb latt", None)], pattern="^Zorb" "latt")

    def test_a_tool_s_name_after_generated_with_in_an_added_line(self):
        sha = self.repo.commit("A change", files={"a.md": "co-auth" "ored by " + C + "\ngener" "ated with Gem" "ini\n"
                                                         "written by a person\n"})
        code, out = self.run_check(self.base)
        self.assert_fails((code, out), sha, "attribution line (file 1, line 1)")
        self.assert_fails((code, out), sha, "attribution line (file 1, line 2)")
        self.assertNotIn("(file 1, line 3)", out)


class ClassesCase(unittest.TestCase):
    """The copy for matching, walked over every character of its classes as the language's character tables give
    them: a forbidden text, the private pattern's included, with such a character inside it, or in place of its space,
    its dash or its line break, is refused in a message, in a name and in an added line."""

    TAKEN_OUT = ("Mn", "Me", "Cf", "Cc", "Cs", "Co", "Cn")  # marks, format, control, surrogate, private use, unassigned

    @classmethod
    def setUpClass(cls):
        import unicodedata
        cls.check = load("check.py")
        everything = [chr(point) for point in range(0x110000)]
        cls.breaks = [ch for ch in everything if len(("a" + ch + "b").splitlines()) > 1]
        breaks = set(cls.breaks)
        rest = [ch for ch in everything if ch not in breaks]
        cls.spaces = [ch for ch in rest if ch.isspace()]
        cls.taken_out = [ch for ch in rest if not ch.isspace() and (
            unicodedata.category(ch) in cls.TAKEN_OUT
            or (unicodedata.category(ch) == "Lo" and "FILLER" in unicodedata.name(ch, "").split()))]
        cls.dashes = [ch for ch in rest if unicodedata.category(ch) == "Pd" or (
            unicodedata.category(ch) == "Sm" and "MINUS" in unicodedata.name(ch, "").split()
            and "SET" not in unicodedata.name(ch, "").split())]

    def checker(self, pattern=None):
        import re as regex
        if not pattern:
            return self.check.Checker(None, lambda sha: False)
        if not hasattr(self.check, "judge_secret"):
            return self.check.Checker(regex.compile(pattern), lambda sha: False)
        os.environ["COMMIT_CHECK_PRIVATE_PATTERN"] = pattern  # as the check takes the secret
        try:
            return self.check.Checker(self.check.judge_secret("COMMIT_CHECK_PRIVATE_PATTERN"), lambda sha: False)
        finally:
            os.environ.pop("COMMIT_CHECK_PRIVATE_PATTERN", None)

    def refused_everywhere(self, text, prop):
        message = self.checker(PRIVATE_PATTERN)
        message.prose("x", f"A plain subject\n\n{text}", lambda n: "w")
        line = self.checker(PRIVATE_PATTERN)
        line.added_line("x", 1, 1, text)
        return any(prop in found for found in message.findings) and any(prop in found for found in line.findings)

    def first_survivor(self, characters, make, prop):
        """The first character that lets the text through, for the message of a failed test."""
        for ch in characters:
            if not self.refused_everywhere(make(ch), prop):
                return f"U+{ord(ch):04X}"
        return None


class ClassesTest(ClassesCase):
    """The classes of characters the copy is made by, held character by character."""

    def test_every_character_taken_out_inside_a_forbidden_text_lets_nothing_through(self):
        # Each character on its own, next to a letter of the forbidden text, so that no character can hide another.
        # The assigned ones (marks, format, control, the fillers) go through every place; the unassigned, private and
        # surrogate points, which have no decomposition, through the copy every place matches on.
        import unicodedata
        assigned = [ch for ch in self.taken_out if unicodedata.category(ch) not in ("Cn", "Co", "Cs")]
        others = [ch for ch in self.taken_out if unicodedata.category(ch) in ("Cn", "Co", "Cs")]
        self.assertGreater(len(assigned), 2000)
        for pattern in (PRIVATE_PATTERN, "ZORB" "LATT|QUIX" "OTL"):  # the secret in small letters and in capitals
            message = self.checker(pattern)
            message.prose("x", "\n".join(f"DO{ch}D-17 Zorb{ch}latt lin{ch}ear.app" for ch in assigned),
                          lambda n: f"line {n}")
            for prop in ("tracker code", "private pattern", "tracker address"):
                caught = {found.rsplit("(", 1)[1] for found in message.findings if f": {prop} (" in found}
                missing = [ch for number, ch in enumerate(assigned, 1) if f"line {number})" not in caught]
                self.assertEqual([f"U+{ord(ch):04X}" for ch in missing[:5]], [], (pattern, prop))
        small, capitals = self.checker(PRIVATE_PATTERN), self.checker("ZORB" "LATT|QUIX" "OTL")
        for ch in assigned:
            for checker in (small, capitals):  # the secret in small letters and in capitals, in a line and in a name
                checker.findings = []
                checker.added_line("x", 1, 1, f"DO{ch}D-17 Zorb{ch}latt")
                if len(checker.findings) != 2 or checker.name_passes(f"Cl{ch}aude", OWN) \
                        or checker.name_passes(f"Zorb{ch}latt", OWN):
                    self.fail(f"U+{ord(ch):04X} lets a forbidden text through in a line or a name")
        # Every one of them between two letters, so that each stands next to a letter and none next to another.
        copy = self.check.normalise("O" + "O".join(others) + "O")
        if copy != "o" * (len(others) + 1):
            survivors = [ch for ch in others if self.check.normalise(f"DO{ch}D") != "dod"]
            self.fail(", ".join(f"U+{ord(ch):04X}" for ch in survivors[:5]))

    def test_plus_minus_signs_and_the_gap_fillers_of_other_scripts_stay_as_they_are(self):
        self.assertEqual(self.check.normalise("a\u00b1b\u2213c"), "a\u00b1b\u2213c")
        self.assertEqual(self.check.normalise("a\ua8f9b"), "a\ua8f9b")
        self.assertEqual(self.check.normalise("a\u2216b"), "a\u2216b")  # SET MINUS is no dash
        self.assertEqual(self.check.normalise("a\u02d7b"), "a\u02d7b")  # a modifier letter named MINUS is no sign
        self.assertEqual(self.check.normalise("\uac00\ub098\ub2e4 \u6f22\u5b57"), "\uac00\ub098\ub2e4 \u6f22\u5b57")

    def test_the_classes_are_not_empty(self):
        # Shown so that a change of the language's tables cannot empty a class and leave the walk with nothing.
        self.assertGreater(len(self.taken_out), 900000)
        self.assertGreater(len(self.spaces), 15)
        self.assertGreater(len(self.dashes), 25)
        self.assertGreater(len(self.breaks), 6)

    def test_every_space_and_every_dash_in_place_of_a_forbidden_text_s_own(self):
        for ch in self.spaces:
            with self.subTest(point=f"U+{ord(ch):04X}"):
                self.assertTrue(self.refused_everywhere(f"{T}{ch}17", "tracker code"))
        for ch in self.dashes:
            with self.subTest(point=f"U+{ord(ch):04X}"):
                self.assertTrue(self.refused_everywhere(f"{T}{ch}17", "tracker code"))
                self.assertFalse(self.checker().name_passes(f"GPT{ch}4", OWN))


class ClassesMoreTest(ClassesCase):
    """Line breaks and accents in the copy. A class of its own, so that the four shares of the tests, cut by their
    number, stay even in seconds."""

    def test_every_line_break_ends_a_line_before_a_trailer(self):
        for ch in self.breaks:
            with self.subTest(point=f"U+{ord(ch):04X}"):
                message = self.checker()
                message.prose("x", f"Plain words.{ch}" + AI_COAUTHOR, lambda n: f"line {n}")
                self.assertTrue(any("attribution line" in found for found in message.findings), ch)
                line = self.checker()
                line.added_line("x", 1, 1, f"plain{ch}see {T}-17")
                self.assertTrue(any("tracker code" in found for found in line.findings), ch)

    def test_an_accent_is_folded_away_and_a_word_split_where_cases_meet(self):
        self.assertTrue(self.refused_everywhere("D\u00d3D-17", "tracker code"))
        self.assertFalse(self.checker().name_passes("GPT" "Bot", OWN))
        self.assertFalse(self.checker().name_passes("\uff23\uff4c\uff41\uff55\uff44\uff45\uff22\uff4f\uff54", OWN))
        self.assertTrue(self.checker().name_passes("\uac00\ub098\ub2e4", OWN))  # Korean syllables come back whole


class TextsTest(unittest.TestCase):
    """The README says what the code holds: the closed paths are the desk's, and every list is written out in it."""

    def setUp(self):
        self.readme = (HERE / "README.md").read_text(encoding="utf-8")
        self.check = load("check.py")

    def test_the_closed_paths_in_the_readme_are_the_desk_s(self):
        sys.path.insert(0, str(HERE.parents[1] / "tools" / "desk"))
        import pr_files
        self.assertIn("The paths closed to outside pull requests", self.readme)
        section = self.readme.split("The paths closed to outside pull requests", 1)[1].split("\n\n", 1)[0]
        named = [name for name in re.findall(r"`([^`]+/)`", section.split("Allowed in them", 1)[0])]
        self.assertEqual(sorted(named), sorted(pr_files.PROTECTED_FOLDERS))
        self.assertIn("the rest of `bench/`", section)
        self.assertEqual(pr_files.PAGE_TEXT, "tools/site/strings/")
        self.assertIn("`tools/site/strings/`", section)

    def test_every_word_of_every_list_stands_in_the_readme(self):
        text = self.readme.casefold()
        for word in self.check.ATTRIBUTION_WORDS:
            with self.subTest(word=word):
                self.assertRegex(text, r"(?<![a-z])" + re.escape(word) + r"(?![a-z])")
        for verb in ("generated", "co-authored", "coauthored", "assisted", "authored", "written", "drafted", "produced",
                     "made", "created", "built", "prepared", "implemented"):
            with self.subTest(verb=verb):
                self.assertIn(verb, text)
        for name in ("claude", "anthropic", "openai", "chatgpt", "gpt", "codex", "gemini", "bard", "copilot", "cursor",
                     "devin", "antigravity", "llama", "mistral", "deepseek", "grok", "windsurf", "aider", "cline", "qwen",
                     "tabnine", "codeium", "codewhisperer", "jules", "perplexity", "o1", "o3", "o4-mini"):
            with self.subTest(name=name):
                self.assertRegex(text, r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])")
        for phrase in ("with help of", "with the help of", "with help from", "with the help from", "ai-generated",
                       "ai-assisted"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)
        self.assertEqual(len(self.check.AI_NAMES), 28)
        self.assertEqual(len(self.check.ATTRIBUTION_WORDS), 22)
        self.assertEqual(len(self.check.MADE_VERBS), 12)
        self.assertEqual(len(self.check.LOCAL_PATHS), 11)
        self.assertEqual(len(self.check.TOOLING_IDS), 7)

    def test_the_readme_says_the_merge_commit_is_read_ahead_by_main_s_own_verdict(self):
        text = " ".join(self.readme.split())
        self.assertIn("judged by the same function that judges every commit on main's push", text)
        self.assertIn("the displayed name GitHub writes on a merge commit must be the login of its account, but for "
                      "letter case, or empty", text)
        self.assertIn("90 seconds in all", text)

    def test_the_readme_s_numbers_are_the_code_s(self):
        text = " ".join(self.readme.split())
        self.assertTrue(hasattr(self.check, "API_WAITS"), "the waits between the tries, as one constant")
        words = {4: "four", 5: "five", 6: "six"}
        waits = self.check.API_WAITS
        self.assertIn(f"each thing asked up to {words[len(waits) + 1]} times, waits of "
                      + ", ".join(str(wait) for wait in waits[:-1]) + f" and {waits[-1]} seconds, each try at most "
                      f"{self.check.API_TRY:.0f} seconds, and {self.check.API_BUDGET:.0f} seconds in all", text)

    def test_the_readme_names_every_way_that_cannot_stand_and_the_judge_refuses_each(self):
        text = " ".join(self.readme.split())
        many = "".join("(?:a|-)" for _ in range(12))
        for phrase, secret in (("it takes a character", "(?:zorb)?"), ("no two spaces stand side by side", "zorb  latt"),
                               ("a start has nothing before it and an end nothing after it", "zorb^latt"),
                               ("the positions at one place can all be true together", "zorb\\b\\Blatt"),
                               ("a back reference points to a group that stands closed before it", "(?:(zorb)|x)\\1latt"),
                               ("a repeat can run at least once", "zorb{0}latt"),
                               (f"it is one of at most {self.check.WAYS_LIMIT:,} ways", many)):
            with self.subTest(phrase=phrase):
                self.assertIsInstance(judge_of(self.check, secret), self.check.Problem)
                self.assertIn(phrase, text)

    def test_the_readme_names_the_secret_s_one_message_and_what_a_part_must_match(self):
        text = " ".join(self.readme.split())
        self.assertIn("the secret is expected and missing, is not in the form the check takes, or is not a regular "
                      "expression", text)
        self.assertIn("a secret not in the form the check takes", text)
        self.assertIn("matches every character it names (by itself, as a member of a set, as a code point of a range), "
                      "with its small letter and its capital, and every code point that `\\s` or `\\d` in it matches "
                      "by itself", text)

    def test_no_number_of_main_s_history_stands_in_the_readme(self):
        self.assertNotRegex(self.readme, r"\d+ (?:added )?lines? of \d+ commits")


class ThirdLookTest(RepoTestCase):
    """Inputs that the third look found, each with the outcome the check must give."""

    def merge(self, message, side):
        env = {"GIT_AUTHOR_NAME": OWN_LOGIN, "GIT_AUTHOR_EMAIL": OWN, "GIT_COMMITTER_NAME": OWN_LOGIN,
               "GIT_COMMITTER_EMAIL": OWN}
        self.repo.git("merge", "-q", "--no-ff", "-m", message, side, env=env)
        return self.repo.head()

    def renamed_against_main(self, new_name):
        """A branch renames a file that main changes after the branch forked; main merges the branch, as GitHub does
        when a pull request is merged without taking main in first (the merge's first parent holds the old name)."""
        start = self.repo.commit("A file", files={"notes.txt": "one\ntwo\nthree\n"})
        self.repo.git("checkout", "-q", "-b", "side")
        self.repo.git("mv", "notes.txt", new_name)
        self.repo.commit("Rename the file", files={})
        self.repo.git("checkout", "-q", "main")
        self.repo.commit("Change the file", files={"notes.txt": "one\ntwo\nfour\n"})
        merge = self.merge("Merge the side branch", "side")
        listed = self.repo.git("diff-tree", "-r", "-c", "--no-commit-id", "--name-status", "-z", "-M", merge)
        self.assertEqual(listed.split("\0")[0][:1], "R")  # the combined list's renamed entry, with one path
        return start, merge

    def test_a_merge_whose_combined_list_holds_a_renamed_path_is_read(self):
        start, _ = self.renamed_against_main("kept.txt")
        code, out = self.run_check(start)
        self.assertEqual(code, 0, out)
        self.assertIn("3 commits checked", out)

    def test_the_renamed_path_of_a_merge_s_combined_list_is_held_to_the_rules(self):
        start, merge = self.renamed_against_main(f"{TRACKER_CODE}.txt")
        self.assert_fails(self.run_check(start), merge, "tracker code (path 1)")

    def test_the_private_pattern_holds_whatever_the_case_the_secret_is_written_in(self):
        for text in (PRIVATE_WORD.upper(), "Zorb\u200blatt", "\uff3aorblatt", "Zo\u0301rblatt"):
            with self.subTest(point=[f"U+{ord(ch):04X}" for ch in text if ord(ch) > 127]):
                sha = self.repo.commit(f"Thanks to {text}", files={"a.txt": f"{text}\n"})
                code, out = self.run_check(self.repo.git("rev-parse", "HEAD^"), pattern="Zorb" "latt")
                self.assert_fails((code, out), sha, "private pattern (message line 1)", hidden=(PRIVATE_WORD,))
                self.assertIn(f"commit {sha[:12]}: private pattern (file 1, line 1)", out)

    def test_a_secret_the_copy_can_never_meet_stops_the_run_without_showing_it(self):
        self.repo.commit("A change")
        for secret in ("(?i)jos\u00e9", "jose\u0301", "stra\u00dfe", "zorb\u200blatt", "zorb\tlatt", "zorb\u2013latt",
                       "zorb\u2238latt", "zorb\u3164latt", "zorb\\x00", "zorb\\u00e9", "zorb\\N{NO-BREAK SPACE}",
                       "zorb\\001", "zorb\\0", "zorb\\tlatt", "zorb {2}latt", "zorb\\s\\slatt", "zorb\\s{2}latt",
                       "zorb\\ \\ latt", "zorb[ ][ ]latt", "zorb[\\b]latt", "zorb[\\1]latt", "zorb[\\11]latt",
                       "zorb[\\12]latt", "zorb[\\37]latt", "zorb[[a]latt", "zorb[a--z]latt", "zorb[a&&b]latt",
                       "zorb[a||b]latt", "zorb\uff08a\uff09", "\uff3aorblatt", "zorb\u2122+",
                       "zorb\\\u00b9", "zorb  latt", "zorb\u00a0latt", "(?a)zorb" "latt", "(?-i:Z)orb" "latt", "\u037e",
                       "\uf900", "zorb\u2126", "zorb\u212a", "zorb\u03f4", "zorb\u0131",
                       # what the copy joins or puts in another order, and what a tree can name
                       "\u1100\u1161", "zorb\u302e\u1715latt", "zorb\u09c7\u09be", "( )( )", "(?: ){2}", "(a| ) ",
                       " x? ", " (?= )", "( )\\1", "(?P<s>\\s)(?P=s)", "[a ] ", "[^\\w\\W]", "[^\\s\\S]", "[^\\S] ",
                       " \\B ", "(?s: ){2}", "(?a:x)", "zorb..latt", "zorb.*latt", "zorb\\w", "zorb[^x]", "zorb\\S", "zorb\\D",
                       "a*", "\\b", "^\\Ba", "a$a", "a^b", "\\b\\Ba", "a\\ba", "zorb{0}", "(zorb\\1)", "(?=zorb)zorb" "latt", "(?>zorb)",
                       "zorb++", "(z)?(?(1)orb|x)", "(?<!x)zorb", "[^\\S](?=.)\\S", "(zorb\\1)"):
            with self.subTest(secret=secret.encode("unicode_escape").decode()):
                code, out = self.run_check(self.base, pattern=secret)
                self.assertEqual(code, 1, out)
                self.assertRegex(out, r"^::error::the private pattern given in the secret (is not in the form the "
                                      r"check takes: a part of it is outside the closed list, it has more ways than "
                                      r"the check counts or a way that cannot match a copy, or a part of it matches "
                                      r"what a copy cannot hold or does not match all it names|is not a regular "
                                      r"expression)$")
                self.assertNotIn(secret, out)
                self.assertNotIn("Warning", out)  # nothing Python says about the secret reaches the log
                self.assertNotIn("position", out)
                self.assertEqual(out.count("\n"), 1, out)  # the fixed message and nothing else

    def test_a_secret_in_capitals_reaches_as_one_in_small_letters(self):
        for number, secret in enumerate(("ZORB" "LATT", "Zorb latt|zorb" "latt", "(?i)zorb\\s?latt",
                                         "[zZ]orb(l)\\1?att", "(?x) z o r b latt", "zorb\\x6catt",
                                         "zorb\\N{LATIN SMALL LETTER L}att", "zorb\\154att", "zorb\\s{1,3}latt|zorb" "latt",
                                         "zorb\\s+latt|zorb" "latt", "(zorb)\\1?latt", "(?P<w>zorb)(?P=w)?latt",
                                         "[a-z]orb" "latt", "\\bzorb\\B", "zorb\\s?latt", "[\\uac00-\\ud7a3]{0,9}zorb",
                                         "\\bzorb[\\s-]?latt\\b", "zorb\\d*latt")):
            with self.subTest(secret=secret.encode("unicode_escape").decode()):
                sha = self.repo.commit("Thanks to Zorb\u200blatt", files={f"a{number}.txt": "ZORB\u0301LATT\n"})
                code, out = self.run_check(sha + "~1", pattern=secret)
                self.assert_fails((code, out), sha, "private pattern (message line 1)", hidden=(PRIVATE_WORD,))
                self.assertIn(f"commit {sha[:12]}: private pattern (file 1, line 1)", out)

    def test_a_secret_in_a_script_without_cases_or_accents_is_taken(self):
        word = "\ub3c4\ub2f4"  # two Korean syllables, which the copy keeps whole
        sha = self.repo.commit(f"About {word}")
        self.assert_fails(self.run_check(self.base, pattern=word), sha, "private pattern (message line 1)")

    def test_a_path_that_begins_with_the_home_folders_of_macos_is_a_home_folder(self):
        sha = self.repo.commit("A change", files={"Us" "ers/somebody/notes.md": "plain\n"})
        self.assert_fails(self.run_check(self.base), sha, "local path (path 1)")
        sha = self.repo.commit("Us" "ers/somebody/notes.md is where it was")
        self.assert_fails(self.run_check(self.base), sha, "local path (message line 1)")

    def test_a_co_author_line_with_no_space_after_its_colon_in_an_added_line_is_refused(self):
        sha = self.repo.commit("A change", files={"a.txt": "Co-" "Authored-" "By:" + C + " <x@example.org>\n"})
        self.assert_fails(self.run_check(self.base), sha, "attribution line (file 1, line 1)")

    def test_a_key_of_several_words_ending_in_by_is_refused_in_a_middle_paragraph(self):
        sha = self.repo.commit("A change\n\nSigned-" "off-" "by: A Person\nand more words\n\nThe end.")
        self.assert_fails(self.run_check(self.base), sha, "attribution line (message line 3)")

    def test_a_word_in_utf_16_or_utf_32_after_an_odd_number_of_bytes_is_read(self):
        word = "\ub3c4\ub2f4"
        for label, data in (("UTF-16LE from byte 1", b"\x89" + word.encode("utf-16-le")),
                            ("UTF-32BE from byte 3", b"\x89PN" + word.encode("utf-32-be"))):
            with self.subTest(label=label):
                sha = self.repo.commit("A change", files={"z.bin": data})
                code, out = self.run_check(self.repo.git("rev-parse", "HEAD^"), pattern=word)
                self.assert_fails((code, out), sha, f"private pattern (path 1, read as {label}")

    def test_the_last_line_of_a_file_without_a_final_line_break_is_read_as_changed(self):
        self.repo.commit("A file", files={"a.txt": "one\ntwo"})
        start = self.repo.head()
        sha = self.repo.commit("A change", files={"a.txt": "one\nthree"})
        self.assert_passes(self.run_check(start))
        sha = self.repo.commit("A change", files={"a.txt": f"one\n{TRACKER_CODE}"})
        self.assert_fails(self.run_check(start), sha, "tracker code (file 1, line 2)")


class MergeKindTest(RepoTestCase):
    """A commit with more than one parent, as a kind: real small merges for every status git prints in a combined
    list. In each, every listed path is read and held to the rules on the merge commit itself, and nothing stops the
    reading."""

    def setUp(self):
        super().setUp()
        self.n = 0

    def merge(self, first, second, resolve=None, message="Merge"):
        """Merges branch `second` into `first` (first parent), resolving with `resolve` when given."""
        self.repo.git("checkout", "-q", first)
        env = {"GIT_AUTHOR_NAME": OWN_LOGIN, "GIT_AUTHOR_EMAIL": OWN, "GIT_COMMITTER_NAME": OWN_LOGIN,
               "GIT_COMMITTER_EMAIL": OWN}
        # git needs a name and an address to merge, also without committing; a conflict (1) is resolved below.
        done = subprocess.run(["git", "merge", "-q", "--no-ff", "--no-commit", second], cwd=self.repo.root,
                              capture_output=True, env={**clean_env(), "GIT_CONFIG_GLOBAL": os.devnull,
                                                        "GIT_CONFIG_NOSYSTEM": "1", **env})
        self.assertIn(done.returncode, (0, 1), done.stderr)
        self.assertTrue((self.repo.root / ".git" / "MERGE_HEAD").exists(), "git began no merge")
        if resolve:
            resolve()
        self.repo.git("add", "-A")
        self.repo.git("commit", "-q", "--allow-empty", "-m", message, env=env)
        return self.repo.head()

    def write(self, name, content):
        path = self.repo.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content)

    def side(self, name, start, work):
        self.repo.git("checkout", "-q", "-b", name, start)
        work()
        self.repo.git("add", "-A")
        self.repo.commit(f"Work on {name}", files={})

    def statuses(self, merge):
        listed = self.repo.git("diff-tree", "-r", "-c", "--no-commit-id", "--name-status", "-z", "-M", merge)
        fields = [field for field in listed.split("\0") if field]
        return fields[0::2]

    def judged(self, start, merge, expect_status):
        """Every path of the merge's combined list is refused on the merge itself, and nothing stops the reading."""
        statuses = self.statuses(merge)
        self.assertTrue(any(status.startswith(expect_status[:1]) or expect_status in status for status in statuses),
                        statuses)
        code, out = self.run_check(start, merge)
        self.assertEqual(code, 1, out)
        self.assertNotIn("cannot be read", out)
        for number in range(1, len(statuses) + 1):
            self.assertIn(f"commit {merge[:12]}: tracker code (path {number})", out)
        return out

    def base_with(self, files):
        start = self.repo.commit("Files", files=files)
        self.repo.git("branch", "-q", "trunk", start)
        return start

    def test_changed_on_both_sides(self):
        name = f"{TRACKER_CODE}-both.txt"
        start = self.base_with({name: "1\n2\n3\n4\n5\n"})
        self.side("left", start, lambda: self.write(name, "one\n2\n3\n4\n5\n"))
        self.side("right", start, lambda: self.write(name, "1\n2\n3\n4\nfive\n"))
        self.judged(start, self.merge("left", "right"), "MM")

    def renamed_and_changed(self, first_renames):
        old, new = "old.txt", f"{TRACKER_CODE}-new.txt"
        start = self.base_with({old: "1\n2\n3\n4\n5\n6\n7\n8\n"})
        self.side("renames", start, lambda: self.repo.git("mv", old, new))
        self.side("changes", start, lambda: self.write(old, "1\n2\n3\n4\n5\n6\n7\neight\n"))
        first, second = ("renames", "changes") if first_renames else ("changes", "renames")
        return start, self.merge(first, second)

    def test_renamed_on_one_side_and_changed_on_the_other_with_the_change_first(self):
        start, merge = self.renamed_and_changed(first_renames=False)
        self.judged(start, merge, "RM")

    def test_renamed_on_one_side_and_changed_on_the_other_with_the_rename_first(self):
        start, merge = self.renamed_and_changed(first_renames=True)
        self.judged(start, merge, "MR")

    def test_renamed_on_both_sides(self):
        old, new = "old.txt", f"{TRACKER_CODE}-new.txt"
        start = self.base_with({old: "1\n2\n3\n4\n5\n6\n7\n8\n"})

        def left():
            self.repo.git("mv", old, new)
            self.write(new, "one\n2\n3\n4\n5\n6\n7\n8\n")

        def right():
            self.repo.git("mv", old, new)
            self.write(new, "1\n2\n3\n4\n5\n6\n7\neight\n")
        self.side("left", start, left)
        self.side("right", start, right)
        self.judged(start, self.merge("left", "right"), "MM")

    def test_renamed_in_the_merge_itself_beside_files_added_there(self):
        # The merge renames a file both parents hold and adds two files: git lists the rename against both parents
        # and the additions against both, one path each; a later commit takes the renamed file away again.
        start = self.base_with({"orig.txt": "1\n2\n3\n4\n5\n6\n7\n8\n"})
        self.side("left", start, lambda: self.write("a.txt", "a\n"))
        self.side("right", start, lambda: self.write("b.txt", "b\n"))

        def evil():
            self.repo.git("mv", "orig.txt", f"A-{PRIVATE_WORD}-{TRACKER_CODE}.txt")
            self.write(f"R-{TRACKER_CODE}.md", "plain\n")  # a path that begins as a status of a rename would
            self.write(f"z-{TRACKER_CODE}.txt", "plain\n")
        merge = self.merge("left", "right", resolve=evil)
        self.assertEqual(self.statuses(merge)[0], "RR")
        self.repo.git("rm", "-q", f"A-{PRIVATE_WORD}-{TRACKER_CODE}.txt")
        self.repo.commit("Take it away", files={})
        code, out = self.run_check(start, pattern=PRIVATE_PATTERN)
        self.assertEqual(code, 1, out)
        self.assertNotIn("cannot be read", out)
        self.assertIn(f"commit {merge[:12]}: private pattern (path 1)", out)
        for number in (1, 2, 3):
            self.assertIn(f"commit {merge[:12]}: tracker code (path {number})", out)
        self.assertNotIn(PRIVATE_WORD, out)

    def test_added_on_both_sides(self):
        name = f"{TRACKER_CODE}-added.txt"
        start = self.base_with({"keep.txt": "k\n"})
        self.side("left", start, lambda: self.write(name, "left\n"))
        self.side("right", start, lambda: self.write(name, "right\n"))
        self.judged(start, self.merge("left", "right", resolve=lambda: self.write(name, "left\nright\n")), "MM")

    def test_added_in_the_merge_itself(self):
        start = self.base_with({"keep.txt": "k\n"})
        self.side("left", start, lambda: self.write("a.txt", "a\n"))
        self.side("right", start, lambda: self.write("b.txt", "b\n"))
        merge = self.merge("left", "right", resolve=lambda: self.write(f"{TRACKER_CODE}-new.txt", "new\n"))
        self.assertEqual(self.statuses(merge), ["AA"])
        self.judged(start, merge, "AA")

    def test_a_change_of_type_in_the_merge(self):
        name = f"{TRACKER_CODE}-link"
        start = self.base_with({name: "target\n"})
        self.side("left", start, lambda: self.write("a.txt", "a\n"))
        self.side("right", start, lambda: self.write("b.txt", "b\n"))

        def to_link():
            (self.repo.root / name).unlink()
            os.symlink("somewhere-else", self.repo.root / name)
        self.judged(start, self.merge("left", "right", resolve=to_link), "TT")

    def test_a_file_that_is_not_text_changed_in_the_merge(self):
        name = f"{TRACKER_CODE}.bin"
        start = self.base_with({name: b"\x89PNG\x00\x01"})
        self.side("left", start, lambda: self.write("a.txt", "a\n"))
        self.side("right", start, lambda: self.write("b.txt", "b\n"))
        word = "\ub3c4\ub2f4"
        merge = self.merge("left", "right", resolve=lambda: self.write(name, b"\x89PNG\x00" + word.encode("utf-16-le")))
        out = self.judged(start, merge, "MM")
        code, out = self.run_check(start, merge, pattern=word)
        self.assertIn(f"commit {merge[:12]}: private pattern (path 1, read as UTF-16LE from byte", out)

    def test_added_on_one_side_and_changed_in_the_merge(self):
        name = f"{TRACKER_CODE}-later.txt"
        start = self.base_with({"keep.txt": "k\n"})
        self.side("adds", start, lambda: self.write(name, "1\n2\n"))
        self.side("other", start, lambda: self.write("b.txt", "b\n"))
        merge = self.merge("other", "adds", resolve=lambda: self.write(name, "1\n2\nthree\n"))
        self.assertEqual(self.statuses(merge), ["AM"])
        self.judged(start, merge, "AM")

    def test_deleted_in_the_merge_where_the_parents_differed_and_a_path_after_it(self):
        start = self.base_with({"a-gone.txt": "1\n2\n3\n4\n5\n"})
        self.side("left", start, lambda: self.write("a-gone.txt", "one\n2\n3\n4\n5\n"))
        self.side("right", start, lambda: self.write("a-gone.txt", "1\n2\n3\n4\nfive\n"))

        def resolve():
            self.repo.git("rm", "-q", "-f", "a-gone.txt")
            self.write(f"b-{TRACKER_CODE}.txt", "new\n")
        merge = self.merge("left", "right", resolve=resolve)
        self.assertEqual(self.statuses(merge), ["DD", "AA"])
        code, out = self.run_check(start, merge)
        self.assertNotIn("cannot be read", out)
        self.assert_fails((code, out), merge, "tracker code (path 2)")
        self.assertNotIn(f"commit {merge[:12]}: tracker code (path 1)", out)

    def test_a_merge_that_keeps_a_file_and_empties_it_and_a_path_after_it(self):
        start = self.base_with({"a-empty.txt": "line1\nline2\n", "z-after.txt": "keep\n"})
        self.side("left", start, lambda: self.write("a-empty.txt", "side1\nline2\n"))
        self.side("right", start, lambda: self.write("a-empty.txt", "line1\nmain2\n"))

        def resolve():
            self.write("a-empty.txt", "")
            self.write("z-after.txt", f"{TRACKER_CODE}\n")
        merge = self.merge("right", "left", resolve=resolve)
        code, out = self.run_check(start, merge)
        self.assertNotIn("cannot be read", out)
        self.assert_fails((code, out), merge, "tracker code (file 2, line 1)")

    def test_a_merge_that_takes_away_both_parents_last_lines_of_a_file(self):
        body = "".join(f"L{n}\n" for n in range(1, 11))
        start = self.base_with({"a-long.txt": body + "BOT\n", "z-after.txt": "keep\n"})
        self.side("left", start, lambda: self.write("a-long.txt", body + "BOT1\n"))
        self.side("right", start, lambda: self.write("a-long.txt", body + "BOT2\n"))

        def resolve():
            self.write("a-long.txt", body)
            self.write("z-after.txt", f"{TRACKER_CODE}\n")
        merge = self.merge("right", "left", resolve=resolve)
        code, out = self.run_check(start, merge)
        self.assertNotIn("cannot be read", out)
        self.assert_fails((code, out), merge, "tracker code (file 2, line 1)")

    def test_lines_that_can_be_aligned_two_ways_are_the_merge_s_own_only_when_added_against_every_parent(self):
        start = self.base_with({"a.txt": "X\n"})
        self.side("left", start, lambda: self.write("a.txt", f"{TRACKER_CODE}\nX\n"))
        self.side("right", start, lambda: self.write("a.txt", f"X\n{TRACKER_CODE}\n"))
        merge = self.merge("left", "right", resolve=lambda: self.write("a.txt", f"{TRACKER_CODE}\nX\n{TRACKER_CODE}\n"))
        code, out = self.run_check(start, merge)
        self.assertNotIn(f"commit {merge[:12]}: tracker code (file", out)  # against each parent one of them stood

    def test_lines_dropped_at_the_top_and_in_the_middle_and_a_line_after_them(self):
        body = "".join(f"L{n}\n" for n in range(1, 11))
        start = self.base_with({"a.txt": "TOP\n" + body, "z.txt": "keep\n"})
        self.side("left", start, lambda: self.write("a.txt", "TOP1\n" + body.replace("L5\n", "L5\nMID1\n")))
        self.side("right", start, lambda: self.write("a.txt", "TOP2\n" + body.replace("L5\n", "L5\nMID2\n")))

        def resolve():
            self.write("a.txt", body.replace("L7\n", f"L7\n{TRACKER_CODE}\n"))
            self.write("z.txt", f"keep\n{TRACKER_CODE}\n")
        merge = self.merge("left", "right", resolve=resolve)
        code, out = self.run_check(start, merge)
        self.assertNotIn("cannot be read", out)
        own = sorted(line.split(": ", 1)[1] for line in out.splitlines() if line.startswith(f"commit {merge[:12]}"))
        self.assertEqual(own, ["tracker code (file 1, line 8)", "tracker code (file 2, line 2)"])

    def test_a_line_that_stood_before_the_check_began_and_is_added_again_by_the_merge(self):
        self.repo.commit("Before", files={"dup.txt": f"L1\n{TRACKER_CODE}\nL3\n"})
        start = self.base_with({"keep.txt": "k\n"})
        self.side("left", start, lambda: self.write("a.txt", "a\n"))
        self.side("right", start, lambda: self.write("b.txt", "b\n"))
        merge = self.merge("left", "right", resolve=lambda: self.write("dup.txt", f"L1\n{TRACKER_CODE}\nL3\n{TRACKER_CODE}\n"))
        self.assert_fails(self.run_check(start, merge), merge, "tracker code (file 1, line 4)")

    def test_a_path_with_a_line_break_in_it_is_paired_by_the_list_not_by_the_patch(self):
        start = self.base_with({"keep.txt": "k\n"})
        self.side("left", start, lambda: self.write("a.txt", "a\n"))
        self.side("right", start, lambda: self.write("b.txt", "b\n"))
        name = "weird\n+++ b/fake.txt"
        merge = self.merge("left", "right", resolve=lambda: self.write(name, f"{TRACKER_CODE}\n"))
        code, out = self.run_check(start, merge)
        self.assertNotIn("cannot be read", out)
        self.assertIn(f"commit {merge[:12]}: tracker code (file 1, line 1)", out)

    def test_sections_that_do_not_pair_with_the_list_of_paths_stop_the_run(self):
        check = load("check.py")
        self.assertTrue(hasattr(check, "git_bytes"), "the reader of differences by the bytes git gives")
        start = self.base_with({"keep.txt": "k\n"})
        self.side("left", start, lambda: self.write("a.txt", "a\n"))
        self.side("right", start, lambda: self.write("b.txt", "b\n"))
        merge = self.merge("left", "right", resolve=lambda: self.write("c.txt", "c\n"))
        real = check.git_bytes
        for change in (lambda out: out + b"diff --git a/x b/x\n",  # one section more than the list has entries
                       lambda out: out.replace(b"diff --git a/c.txt b/c.txt", b"diff --git a/d.txt b/d.txt")):  # a header
            with self.subTest(change=change):
                def changed(repo, *args):
                    out = real(repo, *args)
                    return change(out) if args[:1] == ("diff",) and "--name-status" not in args \
                        and "--raw" not in args else out
                check.git_bytes = changed
                try:
                    outcome = raised(lambda: check.check_commit(str(self.repo.root), merge,
                                                                check.Checker(None, lambda sha: True)))
                finally:
                    check.git_bytes = real
                self.assertIsInstance(outcome, check.Problem)
                self.assertEqual(str(outcome), "a difference cannot be read")

    def test_a_merge_that_adds_a_forbidden_line_to_a_file_attributes_mark_as_no_text(self):
        start = self.base_with({".gitattributes": "*.dat -diff\n", "data.dat": "one\n"})
        self.side("left", start, lambda: self.write("a.txt", "a\n"))
        self.side("right", start, lambda: self.write("b.txt", "b\n"))
        merge = self.merge("left", "right", resolve=lambda: self.write("data.dat", f"one\n{TRACKER_CODE}\n"))
        self.assert_fails(self.run_check(start, merge), merge, "tracker code (file 1, line 2)")

    def plumbed(self, parents, path, content, message):
        """A commit made through git's index alone: the file system of this computer may not hold the path."""
        env = {**clean_env(), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_INDEX_FILE":
               str(self.dir / "plumbed.index"), "GIT_AUTHOR_NAME": OWN_LOGIN, "GIT_AUTHOR_EMAIL": OWN,
               "GIT_COMMITTER_NAME": OWN_LOGIN, "GIT_COMMITTER_EMAIL": OWN}

        def git(*args, data=None):
            done = subprocess.run(["git", *args], cwd=self.repo.root, input=data, capture_output=True, env=env)
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout.decode().strip()
        git("read-tree", parents[0])
        blob = git("hash-object", "-w", "--stdin", data=content.encode())
        git("update-index", "-z", "--index-info", data=b"100644 " + blob.encode() + b"\t" + path + b"\0")
        tree = git("write-tree")
        return git("commit-tree", tree, *[part for parent in parents for part in ("-p", parent)], "-m", message)

    def test_a_path_with_a_line_break_and_a_byte_that_is_no_text_in_one_parent_and_in_a_merge(self):
        name = b"odd\nname-\xff.txt"
        start = self.base_with({"keep.txt": "k\n"})
        single = self.plumbed([start], name, f"{TRACKER_CODE}\n", "A file with an odd name")
        self.assert_fails(self.run_check(start, single), single, "tracker code (file 1, line 1)")
        self.repo.git("branch", "-f", "odd", single)
        self.side("left", "odd", lambda: self.write("a.txt", "a\n"))
        self.side("right", "odd", lambda: self.write("b.txt", "b\n"))
        left, right = self.repo.git("rev-parse", "left"), self.repo.git("rev-parse", "right")
        merged = self.repo.git("merge-tree", "--write-tree", left, right).split()[0]
        self.repo.git("read-tree", merged)
        merge = self.plumbed([left, right], name, f"{TRACKER_CODE}\nagain {TRACKER_CODE}\n", "Merge")
        self.repo.git("read-tree", "HEAD")
        self.assert_fails(self.run_check(single, merge), merge, "tracker code (file 1, line 2)")


    def test_a_path_of_every_byte_a_name_can_hold_in_one_parent_and_in_a_merge(self):
        name = bytes(byte for byte in range(1, 256) if byte != 0x2F)  # all but NUL and the slash
        start = self.base_with({"keep.txt": "k\n"})
        single = self.plumbed([start], name, f"{TRACKER_CODE}\n", "A file with every byte in its name")
        self.assert_fails(self.run_check(start, single), single, "tracker code (file 1, line 1)")
        self.repo.git("branch", "-f", "every", single)
        self.side("left-every", "every", lambda: self.write("a.txt", "a\n"))
        self.side("right-every", "every", lambda: self.write("b.txt", "b\n"))
        left, right = self.repo.git("rev-parse", "left-every"), self.repo.git("rev-parse", "right-every")
        merged = self.repo.git("merge-tree", "--write-tree", left, right).split()[0]
        self.repo.git("read-tree", merged)
        merge = self.plumbed([left, right], name, f"{TRACKER_CODE}\nagain {TRACKER_CODE}\n", "Merge")
        self.repo.git("read-tree", "HEAD")
        self.assert_fails(self.run_check(single, merge), merge, "tracker code (file 1, line 2)")


class ReaderTest(RepoTestCase):
    """The reader of differences refuses what git does not give, and reads what it gives by its own shape."""

    def setUp(self):
        super().setUp()
        self.check = load("check.py")
        self.assertTrue(hasattr(self.check, "git_bytes"), "the reader of differences by the bytes git gives")

    def test_git_failing_and_a_list_or_a_patch_git_does_not_give_are_refused(self):
        check = self.check
        for call in (lambda: check.git_bytes(str(self.repo.root), "cat-file", "-p", "0" * 40),
                     lambda: check.empty_tree(str(self.dir / "nowhere")),
                     lambda: check.entries_of(b"M\0a"), lambda: check.entries_of(b"R100\0a\0"),
                     lambda: check.entries_of(b"M\0a\0x"),
                     lambda: check.entries_of(b"\0a\0"), lambda: check.sections_of(b"not a patch\n")):
            with self.subTest(call=call):
                self.assertIsInstance(raised(call), check.Problem)
        self.assertIsNone(raised(lambda: check.entries_of(b"")))
        self.assertEqual(check.entries_of(b""), [])
        self.assertEqual(check.entries_of(b"R100\0a\0b\0M\0c\0"), [("R100", [b"a", b"b"]), ("M", [b"c"])])

    def test_a_renamed_file_is_read_as_renamed_not_as_added(self):
        self.repo.git("config", "diff.renames", "false")  # a repository's own setting does not decide it
        self.repo.commit("Before", files={"old.txt": f"{TRACKER_CODE}\n"})
        start = self.repo.head()
        self.repo.git("mv", "old.txt", "new.txt")
        sha = self.repo.commit("Rename", files={})
        code, out = self.run_check(start)
        self.assertNotIn(f"commit {sha[:12]}: tracker code (file", out)  # its lines stood before the range
        self.assertEqual(code, 0, out)

    def test_a_commit_without_a_parent_is_read_against_the_empty_tree(self):
        check = self.check
        repo = Repo(self.dir / "root-repo")
        sha = repo.commit("The first commit", files={"a.txt": f"{TRACKER_CODE}\n"})
        checker = check.Checker(None, lambda sha: True)
        self.assertIsNone(raised(lambda: check.check_commit(str(repo.root), sha, checker)))
        self.assertIn(f"commit {sha[:12]}: tracker code (file 1, line 1)", checker.findings)

    def test_a_raw_list_that_does_not_keep_git_s_shape_is_refused(self):
        check = self.check
        sha = self.repo.commit("A change", files={"a.txt": "a\n"})
        real = check.git_bytes
        for shape, listing in (("bytes after its last NUL", b":100644 100644 aaa bbb M\0a.txt\0more"),
                               ("a header of four fields", b":100644 100644 aaa M\0a.txt\0"),
                               ("a header that does not begin with a colon", b"!100644 100644 aaa bbb M\0a.txt\0"),
                               ("a header with no status", b":100644 100644 aaa bbb \0a.txt\0"),
                               ("a header with no path after it", b":100644 100644 aaa bbb M\0")):
            with self.subTest(shape=shape):
                check.git_bytes = lambda repo, *args, listing=listing: listing if "--raw" in args and "diff" in args \
                    else real(repo, *args)
                try:
                    outcome = raised(lambda: check.lines_against(str(self.repo.root), self.base, sha))
                finally:
                    check.git_bytes = real
                self.assertIsInstance(outcome, check.Problem)
                self.assertEqual(str(outcome), "a list of paths cannot be read")

    def test_an_error_of_the_library_is_closed_after_it_is_read(self):
        import email.message
        import io
        check = self.check
        body = io.BytesIO(b'{"message": "Not Found"}')
        headers = email.message.Message()
        headers["Content-Type"] = "application/json"
        error = check.urllib.error.HTTPError("http://x", 404, "Not Found", headers, body)
        self.assertTrue(check.nothing_there(error))
        self.assertTrue(body.closed)


class MergeKindByEntryTest(MergeKindTest):
    """Every shape of merge again, read through the other form: one difference for each entry, by its versions."""

    def run_check(self, start, head=None, *, pattern=None, **kwargs):
        check = load("check.py")
        check.BY_ENTRY[0] = True
        args = ["--repo", str(self.repo.root), "--from", start, "--head", head or self.repo.head(), "--settings",
                str(self.settings()), "--context", "own", "--compare-settings", start, "--verified-shas", os.devnull]
        return in_process(check.main, args, {"COMMIT_CHECK_PRIVATE_PATTERN": pattern} if pattern else {}, check)


class SameVerdictTest(RepoTestCase):
    """The pull request's run builds the merge GitHub will make and judges it with the function main's push uses: the
    same merge gets one verdict both ways."""

    def findings(self, out):
        return sorted(line.split(": ", 1)[1] for line in out.splitlines()
                      if line.startswith(("commit ", "the range: ", "merge commit: ")))

    def both_ways(self, displayed, owner, branch, title, pattern):
        # Main's history holds a merge GitHub made, which names the account that merges.
        self.repo.git("checkout", "-q", "-b", "earlier")
        self.repo.commit("Earlier work")
        self.repo.git("checkout", "-q", "main")
        self.repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #1 from SomeOrg/earlier\n\nEarlier", "earlier",
                      env={"GIT_AUTHOR_NAME": OWN_LOGIN, "GIT_AUTHOR_EMAIL": OWN, "GIT_COMMITTER_NAME": "GitHub",
                           "GIT_COMMITTER_EMAIL": GITHUB})
        tip = self.repo.head()
        self.repo.git("checkout", "-q", "-b", "side")
        head = self.repo.commit("Side work")
        event = {"pull_request": {"number": 7, "title": title, "body": "",
                                  "head": {"ref": branch, "repo": {"owner": {"login": owner}}}},
                 "repository": {"owner": {"login": owner}}}
        fake = self.fake({f"/users/{OWN_LOGIN}": {"login": OWN_LOGIN, "id": 1234567, "name": displayed}})
        ahead = self.run_check(tip, head, event=event, pattern=pattern, extra=["--build-merge"], env_extra=fake.env,
                               verified=[])
        self.repo.git("checkout", "-q", "main")
        self.repo.git("merge", "-q", "--no-ff", "-m", f"Merge pull request #7 from {owner}/{branch}\n\n{title}", "side",
                      env={"GIT_AUTHOR_NAME": displayed or OWN_LOGIN, "GIT_AUTHOR_EMAIL": OWN,
                           "GIT_COMMITTER_NAME": "GitHub", "GIT_COMMITTER_EMAIL": GITHUB})
        merge = self.repo.head()
        on_main = self.run_check(tip, merge, pattern=pattern, verified=[merge], extra=["--require-commits"])
        return ahead, on_main

    def test_one_verdict_on_the_same_merge(self):
        cases = [  # (displayed name, owner, branch, title, pattern, refused)
            ("SOMEONE-made-up", "SomeOrg", "fix-notes", "Fix the notes", "som" "eone-made-up", False),  # the account
            ("SOMEONE-made-up", "SomeOrg", "fix-notes", "Fix the notes", "SOMEONE-mad" "e-up", False),  # its name
            ("SOMEONE-made-up", "SomeOrg", "fix-notes", "Fix the notes", "some" "org", True),  # the repository's owner
            ("SOMEONE-made-up", "SomeOrg", "fix-notes", "Fix the notes", "fix-no" "tes", True),  # the branch
            ("SOMEONE-made-up", "SomeOrg", "fix-notes", "Fix the notes", "the no" "tes", True),  # the title
            ("SOMEONE-made-up", "SomeOrg", "fix-notes", "Fix the notes", "zorb" "latt", False),  # nothing
            (None, "SomeOrg", "fix-notes", "Fix the notes", None, False),
            ("Some Real Person", "SomeOrg", "fix-notes", "Fix the notes", None, True),
            (C + " Code", "SomeOrg", "fix-notes", "Fix the notes", None, True),
            ("SOMEONE-made-up", "SomeOrg", T.lower() + "-17-notes", "Fix the notes", None, True),
            ("SOMEONE-made-up", "SomeOrg", "Us" "ers/someone/notes", "Fix the notes", None, True),
        ]
        for displayed, owner, branch, title, pattern, refused in cases:
            with self.subTest(displayed=displayed, branch=branch, pattern=pattern):
                self.tearDown_repo()
                (code_ahead, out_ahead), (code_main, out_main) = self.both_ways(displayed, owner, branch, title, pattern)
                self.assertEqual(self.findings(out_ahead), self.findings(out_main), out_ahead + out_main)
                self.assertEqual(code_main, 1 if refused else 0, out_main)
                self.assertEqual(code_ahead, code_main, out_ahead)

    def test_main_s_push_is_never_told_a_signature_it_does_not_have(self):
        self.repo.git("checkout", "-q", "-b", "side")
        self.repo.commit("Side work")
        self.repo.git("checkout", "-q", "main")
        self.repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #7 from SomeOrg/side\n\nSide", "side",
                      env={"GIT_AUTHOR_NAME": OWN_LOGIN, "GIT_AUTHOR_EMAIL": OWN, "GIT_COMMITTER_NAME": "GitHub",
                           "GIT_COMMITTER_EMAIL": GITHUB})
        merge = self.repo.head()
        self.assert_fails(self.run_check(self.base, merge, verified=[], extra=["--require-commits"]), merge,
                          "committer address")

    def test_a_pull_request_that_does_not_merge_cleanly_with_main_s_tip_fails_with_a_fixed_message(self):
        self.repo.commit("A file", files={"a.txt": "one\n"})
        tip_before = self.repo.head()
        self.repo.git("checkout", "-q", "-b", "side")
        head = self.repo.commit("Side", files={"a.txt": "two\n"})
        self.repo.git("checkout", "-q", "main")
        tip = self.repo.commit("Main", files={"a.txt": "three\n"})
        code, out = self.run_check(tip, head, event=OWN_EVENT, extra=["--build-merge"], compare=tip_before)
        self.assertEqual(code, 1, out)
        self.assertIn("::error::the pull request does not merge cleanly with main's tip", out)

    def tearDown_repo(self):
        self.repo = Repo(Path(tempfile.mkdtemp(dir=self.dir)) / "repo")
        self.base = self.repo.commit("The base commit")


class SurvivorsTest(RepoTestCase):
    """Inputs for the breaks the machine left standing at fc4337b, each with the outcome the check must give."""

    def text_only(self, event, pattern=None):
        path = self.dir / "text.json"
        path.write_text(json.dumps(event))
        env = clean_env({"COMMIT_CHECK_PRIVATE_PATTERN": pattern} if pattern else None)
        done = subprocess.run([sys.executable, "-I", str(CHECK), "--settings", str(self.settings()), "--context", "own",
                               "--text-only", "--event", str(path)], capture_output=True, text=True, env=env,
                              timeout=120, cwd=self.dir)
        return done.returncode, done.stdout + done.stderr

    def test_a_case_change_inside_a_word_splits_only_names_and_branches(self):
        # For the rules of every place and for the private pattern alike.
        word = "Zorb" "Latt"
        self.repo.commit("Fix the fix" + T + "-17 case and " + word, files={"a.txt": "fix" + T + "-17 " + word + "\n"})
        self.assert_passes(self.run_check(self.base, pattern="zorb latt"))
        for branch, pattern, prop in (("fix" + T + "-17", None, "tracker code"),
                                      ("Zorb" "Latt", "zorb latt", "private pattern")):
            with self.subTest(branch=branch):
                code, out = self.text_only({"pull_request": {"number": 1, "title": "Plain", "body": "",
                                                             "head": {"ref": branch}}}, pattern=pattern)
                self.assertEqual(code, 1, out)
                self.assertIn(f"pull request: {prop} (pull request branch name)", out)

    def test_a_merge_not_made_by_github_keeps_a_plain_name(self):
        self.repo.git("checkout", "-q", "-b", "side")
        self.repo.commit("Side work")
        self.repo.git("checkout", "-q", "main")
        self.repo.git("merge", "-q", "--no-ff", "-m", "Merge the side branch", "side",
                      env={"GIT_AUTHOR_NAME": "A Person", "GIT_AUTHOR_EMAIL": OWN, "GIT_COMMITTER_NAME": "A Person",
                           "GIT_COMMITTER_EMAIL": OWN})
        self.assert_passes(self.run_check(self.base))

    def test_github_s_api_without_a_named_repository_is_no_answer_and_nothing_is_asked(self):
        check = load("check.py")
        self.assertTrue(hasattr(check, "OPENER"), "the opener that follows no redirect")
        asked = []
        saved = os.environ.pop("GITHUB_REPOSITORY", None), check.OPENER
        check.OPENER = type("Opener", (), {"open": staticmethod(
            lambda request, timeout: asked.append(request) or (_ for _ in ()).throw(OSError()))})
        try:
            outcome = raised(lambda: check.api_get("pull", "pulls/1", 1))
        finally:
            check.OPENER = saved[1]
            if saved[0] is not None:
                os.environ["GITHUB_REPOSITORY"] = saved[0]
        self.assertIsInstance(outcome, check.Problem)
        self.assertEqual(str(outcome), "GitHub's API did not answer")
        self.assertEqual(asked, [])

    def test_an_id_that_is_no_number_cannot_be_read(self):
        start = self.github_merge()
        self.repo.commit("A change")
        fake = self.fake({f"/users/{OWN_LOGIN}": {"login": OWN_LOGIN, "id": True, "name": None}})
        code, out = self.run_quietly(start, event=OWN_EVENT, extra=["--build-merge"], env=fake.env)
        self.assertEqual(code, 1, out)
        self.assertIn(SILENT, out)  # an answer not of GitHub's shape is no answer
        self.assertNotIn("author address", out)

    def test_the_owner_of_the_base_stands_in_the_merge_message_when_the_head_names_none(self):
        event = {"pull_request": {"number": 7, "title": "Fix", "body": "", "head": {"ref": "fix"}},
                 "repository": {"owner": {"login": PRIVATE_WORD + "-Org"}}}
        code, out = self.text_only(event, pattern=PRIVATE_PATTERN)
        self.assertEqual(code, 1, out)
        self.assertIn("merge commit: private pattern (message line 1)", out)
        self.assertNotIn(PRIVATE_WORD, out)

    def test_the_merge_message_holds_the_pull_request_s_number(self):
        event = {"pull_request": {"number": 7, "title": "Fix", "body": "", "head": {"ref": "fix"}}}
        code, out = self.text_only(event, pattern="request #7 from")
        self.assertEqual(code, 1, out)
        self.assertIn("merge commit: private pattern (message line 1)", out)
        event["pull_request"]["number"] = "7"  # not a number: GitHub's own number is unknown
        self.assertEqual(self.text_only(event, pattern="request #7 from")[0], 0)

    def test_the_text_check_holds_the_merge_message_to_the_rules(self):
        event = {"pull_request": {"number": 7, "title": "Fix", "body": "",
                                  "head": {"ref": "fix", "repo": {"owner": {"login": T.lower() + "-12"}}}}}
        code, out = self.text_only(event)
        self.assertEqual(code, 1, out)
        self.assertIn("merge commit: tracker code (message line 1)", out)

    def test_with_nobody_known_who_merges_the_merge_is_still_built_and_judged(self):
        self.repo.commit("A change")
        event = {"pull_request": {"number": 7, "title": "Fix", "body": "",
                                  "head": {"ref": "fix", "repo": {"owner": {"login": T.lower() + "-12"}}}}}
        fake = self.fake({})
        code, out = self.run_check(self.base, event=event, extra=["--build-merge"], env_extra=fake.env)
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"commit [0-9a-f]{12}: tracker code \(message line 1\)")
        self.assertEqual(fake.asked, [])

    def test_a_displayed_name_git_cannot_write_is_refused(self):
        start = self.github_merge()
        self.repo.commit("A change")
        fake = self.fake({f"/users/{OWN_LOGIN}": {"login": OWN_LOGIN, "id": 1234567, "name": "<>"}})
        code, out = self.run_check(start, event=OWN_EVENT, extra=["--build-merge"], env_extra=fake.env)
        self.assertEqual(code, 1, out)
        self.assertIn("merge commit: author name (the displayed name of the account that merges cannot be written)", out)

    def github_merge(self):
        self.repo.git("checkout", "-q", "-b", "earlier")
        self.repo.commit("Earlier work")
        self.repo.git("checkout", "-q", "main")
        self.repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #1 from SomeOrg/earlier\n\nEarlier", "earlier",
                      env={"GIT_AUTHOR_NAME": OWN_LOGIN, "GIT_AUTHOR_EMAIL": OWN, "GIT_COMMITTER_NAME": "GitHub",
                           "GIT_COMMITTER_EMAIL": GITHUB})
        return self.repo.head()

    def test_building_the_merge_needs_the_event(self):
        self.repo.commit("A change")
        code, out = self.run_check(self.base, extra=["--build-merge"], verified=[])
        self.assertEqual(code, 1, out)
        self.assertIn("::error::--build-merge needs --event", out)

    def test_a_commit_github_signed_on_the_branch_keeps_its_own_signature_beside_the_built_merge(self):
        sha = self.repo.commit("Made on GitHub", author=(OWN_LOGIN, OWN), committer=("GitHub", GITHUB))
        self.assert_passes(self.run_check(self.base, event=OWN_EVENT, extra=["--build-merge"], verified=[sha]))

    def test_only_the_merge_the_run_built_is_told_a_signature(self):
        sha = self.repo.commit("Made on GitHub", author=(OWN_LOGIN, OWN), committer=("GitHub", GITHUB))
        code, out = self.run_check(self.base, event=OWN_EVENT, extra=["--build-merge"], verified=[])
        self.assert_fails((code, out), sha, "committer address")
        self.assertEqual(out.count("committer address"), 1)


class BoundTest(unittest.TestCase):
    """The breaking script's bounds, closed by construction: the tests with nothing broken run within at least three
    times the slowest record of the commits job's four shares, and a break that meets its bound beside other runs is
    not settled by time until it has met it again with no other run beside it (which main does after the pool)."""

    SLOWEST = 414.2  # seconds: the four shares' sum on the push run of the commits job at 27e2432 (46199901023)

    def setUp(self):
        import types
        self.breaking = load("break_check.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.breaking.tempfile = types.SimpleNamespace(mkdtemp=lambda **kwargs: tempfile.mkdtemp(dir=self.tmp.name))

    def test_the_tests_with_nothing_broken_have_at_least_three_times_the_slowest_record(self):
        import contextlib
        import io
        limits = []

        def standing_in(folder, limit, failfast=True):
            limits.append(limit)
            return "caught", 1, ["a test"]
        self.breaking.run_tests = standing_in
        with contextlib.redirect_stdout(io.StringIO()):
            code = self.breaking.main(["--report", str(Path(self.tmp.name) / "report.json")])
        self.assertEqual(code, 1)  # with nothing broken a test failed: the run stops there
        # the rule is twice the slowest record; the third is room for a runner half again slower
        self.assertGreaterEqual(limits[0], 3 * self.SLOWEST)

    def test_a_break_not_settled_by_time_is_named_with_its_seconds_alone_and_its_share_s_unbroken_seconds(self):
        import contextlib
        import io
        breaking = self.breaking
        answers = iter([("not caught", 5, [])] + [("not settled", 0, ["time"])] * 4)
        breaking.run_tests = lambda folder, limit, failfast=True: next(answers)

        class InThisProcess:
            def __init__(self, max_workers=None, initializer=None, initargs=()):
                if initializer:
                    initializer(*initargs)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def map(self, function, items):
                return [function(item) for item in items]
        real = breaking.concurrent.futures.ProcessPoolExecutor
        breaking.concurrent.futures.ProcessPoolExecutor = InThisProcess
        printed = io.StringIO()
        try:
            with contextlib.redirect_stdout(printed):
                breaking.main(["--shard", "1/100000", "--report", str(Path(self.tmp.name) / "report.json")])
        finally:
            breaking.concurrent.futures.ProcessPoolExecutor = real
        line = [line for line in printed.getvalue().splitlines() if line.startswith("not settled:")]
        self.assertEqual(len(line), 1, printed.getvalue())
        self.assertRegex(line[0], r"by time, [0-9.]+ s alone, its share's tests with nothing broken [0-9.]+ s$")

    def test_a_break_says_why_it_did_not_settle_and_is_run_once_in_its_share(self):
        import ast
        breaking = self.breaking
        calls = []

        def standing_in(folder, limit, failfast=True):
            calls.append(limit)
            return "not settled", 0, ["time"]
        breaking.run_tests = standing_in
        sources = {path.name: path.read_text() for path in HERE.iterdir() if path.suffix in (".py", ".json", ".md")}
        tree = ast.parse(sources["check.py"])
        collector = breaking.Breaks()
        collector.visit(tree)
        entry = breaking.one((self.tmp.name, sources, "check.py", collector.found[0], tree, str(HERE.parent / "workflows")))
        self.assertEqual(entry["result"], "not settled")
        self.assertEqual(entry.get("cause"), "time")  # by its cause; met beside other runs, it is run alone afterwards
        self.assertEqual(len(calls), 1)


class ReachTest(unittest.TestCase):
    """The breaking script counts what its breaks reach: every statement is broken at itself, only inside, or not
    broken, and the three counts add up to all statements of each file it breaks."""

    def test_every_statement_is_counted_once(self):
        import ast
        breaking = load("break_check.py")
        self.assertTrue(hasattr(breaking, "reach"), "the script counts what it reaches")
        for target in breaking.TARGETS:
            with self.subTest(target=target):
                tree = ast.parse((HERE / target).read_text())
                collector = breaking.Breaks()
                collector.visit(tree)
                counted = breaking.reach(tree, collector.found)
                statements = [node for node in ast.walk(tree) if isinstance(node, ast.stmt)]
                not_broken = sum(len(lines) for lines in counted["not broken"].values())
                self.assertEqual(counted["statements"], len(statements))
                self.assertEqual(counted["broken at the statement"] + counted["broken only inside"] + not_broken,
                                 len(statements))
                self.assertIn("Continue", counted["not broken"]) if target == "check.py" else None


# The judge of the secret held against the matcher and the copy, not against itself: a fixed family of secrets, every
# line up to a length over a letter, a hyphen, a space and a tab, between nine pairs of neighbours.
FAMILY_ATOMS = ["a", "a", "-", " ", " ", r"\s", r"\s", "[a ]", "[- ]", r"[\s-]", "[a-]", "\u03b9"]
FAMILY_POSITIONS = ["^", "$", r"\b", r"\B"]
FAMILY_COUNTS = ["?", "*", "+", "{2}", "{1,2}", "{2,3}", "{0,2}", "??", "*?", "+?"]
FAMILY_TAKEN, FAMILY_STOPPED = 535, 2465  # seed 4104, 3,000 secrets, lines of up to 6 and 4: measured on 3.13


def secret_family(seed, many):
    rnd = random.Random(seed)
    names = itertools.count(1)

    def gen(depth):
        r = rnd.random()
        if depth <= 0 or r < 0.40:
            return rnd.choice(FAMILY_ATOMS)
        if r < 0.55:
            return rnd.choice(FAMILY_POSITIONS)
        if r < 0.72:
            return gen(depth - 1) + gen(depth - 1)
        if r < 0.82:
            return "(?:" + gen(depth - 1) + "|" + gen(depth - 1) + ")"
        if r < 0.94:
            body = gen(depth - 1)
            return (body if body in FAMILY_ATOMS else "(?:" + body + ")") + rnd.choice(FAMILY_COUNTS)
        name = "g%d" % next(names)
        return "(?P<%s>%s)%s(?P=%s)" % (name, gen(depth - 1), gen(depth - 1), name)
    patterns, seen = [], set()
    while len(patterns) < many:
        p = "".join(gen(2) for _ in range(rnd.randint(1, 4)))
        if p not in seen:
            seen.add(p)
            patterns.append(p)
    return patterns


def hold_against_the_matcher(check, patterns, longest, wider):
    # Lines of four letters up to longest, and of six up to wider: a mark the copy takes out (COMBINING GREEK
    # YPOGEGRAMMENI) and a code point that a taken character is matched to.
    lines = sorted({""} | {"".join(t) for n in range(1, longest + 1) for t in itertools.product("a- \t", repeat=n)}
                   | {"".join(t) for n in range(1, wider + 1) for t in itertools.product("a- \t\u0345A", repeat=n)})
    copies = [check.normalise(line) for line in lines]
    stable = [line for line, copy in zip(lines, copies) if line == copy]
    moved = [(line, copy) for line, copy in zip(lines, copies) if line != copy]
    contexts = [(u, v) for u in ("", "a", "-") for v in ("", "a", "-")]
    taken = stopped = 0
    holes, dead = [], []
    for p in patterns:
        try:
            compiled = re.compile(p, re.IGNORECASE)
        except re.error:
            continue
        try:
            check.secret_meets_the_copy(check.parser.parse(p, re.IGNORECASE))
        except check.Unmet:
            stopped += 1
            continue
        taken += 1
        ends = {v: re.compile("(?:%s)(?=%s\\Z)" % (p, re.escape(v)), re.IGNORECASE) for v in ("", "a", "-")}
        if any(ends[v].match(u + t + v, len(u)) and not compiled.search(u + c + v) for t, c in moved for u, v in contexts):
            holes.append(p)
        elif min(sum(1 for what, _ in way if what == "character")
                 for way in check.secret_ways(check.parser.parse(p, re.IGNORECASE))) <= longest - 2 \
                and not any(compiled.search(line) for line in stable):
            dead.append(p)
    return taken, stopped, holes, dead


class SecretJudgeTest(unittest.TestCase):
    """The secret is judged on the parser's tree, by two facts from the language's own tables, in one function."""

    def setUp(self):
        self.check = load("check.py")
        self.assertTrue(hasattr(self.check, "secret_ways"), "the judge of the secret on the parser's tree")

    def test_every_accepted_character_keeps_its_copy_beside_itself_and_beside_fixed_neighbours(self):
        check = self.check
        accepted = [chr(code) for code in range(0x110000) if check.accepted(chr(code))]
        self.assertGreater(len(accepted), 100000)
        self.assertIn("\uac00", accepted)
        for left_out in ("\u1161", "\u302e", "\u09be", "\u0301", "\u00e9", "\uff3a", "\u017f", "\u03c2"):
            self.assertNotIn(left_out, accepted)
        failures = []
        for ch in accepted:
            for text in (ch + ch, "a" + ch, ch + "a", "\uac00" + ch, ch + "\uac00", ch + "\u1100", "\u1100" + ch,
                         ch + "\u09c7", "\u09c7" + ch):
                if text != "  " and check.normalise(text) != text.casefold():
                    failures.append(f"U+{ord(ch):04X}")
        self.assertEqual(failures[:5], [])

    def test_the_judge_holds_against_the_matcher_on_a_fixed_family(self):
        # Where a taken secret matches a text as written, between neighbours the copy leaves as they are, it matches the
        # copy between the same neighbours; and it matches some line that is its own copy. Seed 4104, 3,000 secrets,
        # lines of up to 6: measured on Python 3.12 and 3.13.
        self.assertEqual(hold_against_the_matcher(self.check, secret_family(4104, 3000), 6, 4),
                         (FAMILY_TAKEN, FAMILY_STOPPED, [], []))

    def test_ordinary_secrets_within_the_list_are_taken_and_reach_the_copy(self):
        z = "zorb" "latt"
        cases = [("\ub3c4\ub2f4\uc774", "\ub3c4\u200b\ub2f4\uc774"),  # a name in Hangul
                 ("zorb[\\s.-]?latt", "Zorb\u2013Latt"),  # a name in Latin letters with separators
                 ("\\bz\\.?\\s?l\\.?\\b", "Z.\u00a0L."),  # initials
                 ("zorb-?latt|zl\\d{0,3}", "ZORB\u200b-LATT"),  # account names
                 ("zorb\\.latt@example\\.org", "Zorb.Latt@Example.org"),  # an address
                 ("\\b\\d{6}\\b", "no 123\u200b456 here"),  # a number between boundaries
                 ("\\d{3}-\\d{4}", "123\u2212" "4567"),  # a number between separators
                 ("(?x) zorb [\\s.-]? latt | \\b \\d{6} \\b", "zorb\u3000latt"),  # joined, white space ignored
                 ("(?:zorb|quix)\\s+latt", "quix\t\tlatt"),
                 ("\\bZORB\\b", "a zo\u0301rb b")]
        for secret, text in cases:
            with self.subTest(secret=secret):
                os.environ["COMMIT_CHECK_PRIVATE_PATTERN"] = secret
                try:
                    compiled = self.check.judge_secret("COMMIT_CHECK_PRIVATE_PATTERN")
                finally:
                    os.environ.pop("COMMIT_CHECK_PRIVATE_PATTERN", None)
                self.assertTrue(compiled.search(self.check.normalise(text)), text)
        self.assertTrue(z)

    def test_a_character_whose_small_letter_or_capital_is_more_than_one_character_has_no_cases(self):
        check = self.check
        for code in (0x00DF, 0x0130):  # SHARP S, whose capital is two; CAPITAL I WITH DOT ABOVE, whose small letter is two
            with self.subTest(code=f"U+{code:04X}"):
                self.assertIsNone(raised(lambda: check.cases(code)))
                self.assertIsNone(check.cases(code))
        self.assertEqual(check.cases(ord("k")), {ord("k"), ord("K")})

    def test_a_character_named_without_cases_of_one_character_stops_the_run_by_the_form(self):
        check = load("check.py")

        def refused(secret):
            outcome = judge_of(check, secret)
            return isinstance(outcome, check.Problem) and str(outcome) == check.FORM
        real = check.cases
        check.cases = lambda code: None if code == ord("k") else real(code)
        try:
            self.assertTrue(refused("kz"))
        finally:
            check.cases = real
        self.assertFalse(refused("kz"))

    def test_ways_that_cannot_stand_stop_with_the_form_s_message(self):
        check = self.check
        many = "".join("(?:a|-)" for _ in range(12))  # 4,096 ways: more than the judge counts
        for secret in ("zorb[ -!][ -!]latt", "[\\x00-a]zorb", "\\b[\\d]\\b[\\d]", many, "(?:(zorb)|x)\\1latt", "zorb{0}",
                       "(?a:x)zorb", "\\d\\B\\s", "(?:a\\b)+"):
            with self.subTest(secret=secret):
                os.environ["COMMIT_CHECK_PRIVATE_PATTERN"] = secret
                try:
                    outcome = raised(lambda: check.judge_secret("COMMIT_CHECK_PRIVATE_PATTERN"))
                finally:
                    os.environ.pop("COMMIT_CHECK_PRIVATE_PATTERN", None)
                self.assertIsInstance(outcome, check.Problem)
                self.assertEqual(str(outcome), check.FORM)

    def test_a_position_the_parser_does_not_give_stops_and_collecting_is_off_while_the_secret_is_judged(self):
        import re._parser as parser
        check = self.check
        tree = parser.parse("a", re.IGNORECASE)
        tree.data = [(parser.AT, parser.AT_BEGINNING_LINE), (parser.LITERAL, ord("a"))]
        self.assertIsInstance(raised(lambda: check.secret_meets_the_copy(tree)), check.Unmet)
        seen, real = [], check.secret_meets_the_copy
        check.secret_meets_the_copy = lambda parsed: seen.append(check.gc.isenabled())
        os.environ["COMMIT_CHECK_PRIVATE_PATTERN"] = "zorb" "latt"
        try:
            check.judge_secret("COMMIT_CHECK_PRIVATE_PATTERN")
        finally:
            check.secret_meets_the_copy = real
            os.environ.pop("COMMIT_CHECK_PRIVATE_PATTERN", None)
        self.assertEqual(seen, [False])
        self.assertTrue(check.gc.isenabled())

    def test_the_seconds_come_from_the_language_s_tables(self):
        seconds = self.check.seconds()
        self.assertGreater(len(seconds), 100)
        self.assertIn("\u0301", seconds)
        self.assertIn("\u1161", seconds)

    def test_every_kind_of_node_is_judged_or_stops(self):
        import re._constants as constants
        import re._parser as parser
        check = self.check
        corpus = [r"a.b[^c][d-f]\d\s\w(?:g|h)(?P<n>i)(?P=n)(?(n)j|k)(?=l)(?!m)(?<=n)(?<!o)(?>p)q*?r++s{2,3}\bt\B^$\A\Z",
                  r"[\D\S\W]", r"[^\d]"]
        seen = set()

        def walk(items):
            for op, value in items:
                seen.add(op)
                for part in (value if isinstance(value, (tuple, list)) else [value]):
                    if isinstance(part, parser.SubPattern):
                        walk(part)
                    elif isinstance(part, list) and part and isinstance(part[0], (parser.SubPattern, tuple)):
                        for inner in part:
                            walk(inner if isinstance(inner, parser.SubPattern) else [inner])
        for pattern in corpus:
            walk(parser.parse(pattern, re.IGNORECASE))
        taken = {"LITERAL", "IN", "AT", "SUBPATTERN", "BRANCH", "MAX_REPEAT", "MIN_REPEAT", "GROUPREF"}
        for op in constants.OPCODES:
            with self.subTest(op=str(op)):
                tree = parser.parse("a", re.IGNORECASE)
                tree.data = [(op, None)]
                outcome = raised(lambda: check.secret_meets_the_copy(tree))
                if str(op) not in taken:
                    self.assertIsInstance(outcome, check.Unmet, "a kind of node not on the list stops the run")
        self.assertLessEqual(seen, {getattr(parser, name) for name in taken} | {parser.NEGATE, parser.RANGE,
                                                                                 parser.CATEGORY, parser.ANY,
                                                                                 parser.NOT_LITERAL, parser.ASSERT,
                                                                                 parser.ASSERT_NOT, parser.GROUPREF_EXISTS,
                                                                                 parser.ATOMIC_GROUP,
                                                                                 parser.POSSESSIVE_REPEAT})

    def test_the_secret_s_text_is_read_in_one_function_only_and_not_kept_by_the_compiled_pattern(self):
        import ast
        tree = ast.parse((HERE / "check.py").read_text())
        readers = []
        for function in (node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)):
            for node in ast.walk(function):
                if isinstance(node, ast.Attribute) and node.attr == "environ":
                    readers.append(function.name)
        self.assertEqual(sorted(set(readers) & {"judge_secret", "private_pattern"}), ["judge_secret"])
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "judge_secret"]
        self.assertTrue(all(isinstance(arg, ast.Name) and arg.id == "name" for call in calls for arg in call.args))
        os.environ["COMMIT_CHECK_PRIVATE_PATTERN"] = "zorb" "latt"
        try:
            compiled = self.check.judge_secret("COMMIT_CHECK_PRIVATE_PATTERN")
        finally:
            os.environ.pop("COMMIT_CHECK_PRIVATE_PATTERN", None)
        self.assertIn(compiled.pattern, (None, ""))
        self.assertTrue(compiled.search("ZORB" "LATT"))

    def test_inside_the_one_function_each_call_made_to_warn_or_to_raise_ends_in_one_fixed_line(self):
        import contextlib
        import io
        check = self.check
        for target in ("parse", "compile", "judge", "read"):
            for kind in (FutureWarning("Possible nested set at position 5"), ValueError("zorb at position 5")):
                with self.subTest(target=target, kind=type(kind).__name__):
                    saved = (check.parser.parse, check.re._compiler.compile, check.secret_meets_the_copy,
                             check.os.environ.get, check.os.environ.pop)

                    def trouble(*args, **kwargs):
                        if isinstance(kind, Warning):
                            import warnings
                            warnings.warn(kind)
                        raise kind
                    if target == "parse":
                        check.parser.parse = trouble
                    elif target == "compile":
                        check.re._compiler.compile = trouble
                    elif target == "read":  # the environment, however the secret is read from it
                        check.os.environ.get = check.os.environ.pop = trouble
                    else:
                        check.secret_meets_the_copy = trouble
                    printed, said = io.StringIO(), io.StringIO()
                    try:
                        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(said):
                            os.environ["COMMIT_CHECK_PRIVATE_PATTERN"] = "zorb" "latt"
                            try:
                                outcome = raised(lambda: check.judge_secret("COMMIT_CHECK_PRIVATE_PATTERN"))
                            finally:  # the mapping's own pop: the one above may be the trouble
                                type(os.environ).pop(os.environ, "COMMIT_CHECK_PRIVATE_PATTERN", None)
                    finally:
                        (check.parser.parse, check.re._compiler.compile, check.secret_meets_the_copy,
                         check.os.environ.get, check.os.environ.pop) = saved
                    self.assertIsInstance(outcome, check.Problem)
                    self.assertTrue(str(outcome).startswith("the private pattern given in the secret "))
                    self.assertIsNone(outcome.__cause__)
                    self.assertTrue(outcome.__suppress_context__)
                    self.assertEqual(printed.getvalue() + said.getvalue(), "")
                    self.assertTrue(check.gc.isenabled())


class BudgetTest(unittest.TestCase):
    """Every try at GitHub's API in one run shares one budget of 90 seconds on a clock that only runs forward, each try
    the lesser of 10 seconds and what is left; when it runs out the check stops with its own message."""

    def test_a_github_that_does_not_answer_ends_the_run_inside_its_budget_with_a_fixed_message(self):
        check = load("check.py")
        self.assertTrue(hasattr(check, "OPENER"), "one budget for every try at GitHub's API, which follows no redirect")

        class Clock:  # the stand-in clock: a try takes all the time it is given, a wait takes its seconds
            now = 1000.0

            @staticmethod
            def monotonic():
                return Clock.now

            @staticmethod
            def sleep(seconds):
                Clock.now += seconds

        timeouts = []

        def silent(request, timeout):
            timeouts.append(timeout)
            Clock.now += timeout
            raise TimeoutError()

        saved = (check.time, check.OPENER, {key: os.environ.get(key) for key in ("GITHUB_REPOSITORY",)})
        check.time, check.OPENER = Clock, type("Opener", (), {"open": staticmethod(silent)})
        os.environ["GITHUB_REPOSITORY"] = "made-up/repo"
        outcomes = []
        try:
            for path in ("commits/a", "commits/b", "commits/c", "users/x"):
                try:
                    outcomes.append(check.api_get("pull", path, 1))
                except check.Problem as problem:
                    outcomes.append(str(problem))
        finally:
            check.time, check.OPENER = saved[0], saved[1]
            for key, value in saved[2].items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.assertEqual(outcomes, ["GitHub's API did not answer"] * 4)
        self.assertLessEqual(Clock.now - 1000.0, 90.0)
        self.assertTrue(all(timeout <= 10 for timeout in timeouts), timeouts)
        self.assertEqual(timeouts[:5], [10, 10, 10, 10, 10])  # the first thing asked: five tries, waits 2, 5, 10, 20
        self.assertEqual(sum(timeouts), 90.0 - (2 + 5 + 10 + 20))  # then the budget runs out inside the next try

    def test_the_budget_and_the_try(self):
        check = load("check.py")
        self.assertEqual((getattr(check, "API_BUDGET", None), getattr(check, "API_TRY", None)), (90.0, 10.0))



class EdgeTest(RepoTestCase):
    """What the check refuses when its input is not as git, GitHub or a workflow gives it."""

    def call(self, *args, env=None):
        done = subprocess.run([sys.executable, "-I", str(CHECK), *args], capture_output=True, text=True,
                              env=clean_env(env), timeout=120, cwd=self.dir)
        return done.returncode, done.stdout + done.stderr

    def basic(self, *more):
        return ["--repo", str(self.repo.root), "--settings", str(self.settings()), "--context", "own",
                "--from", self.base, "--head", "HEAD", "--compare-settings", self.base, *more]

    def crafted(self, header_lines):
        """A commit object written by hand, which git itself would not make."""
        tree = self.repo.git("rev-parse", "HEAD^{tree}")
        text = "\n".join([f"tree {tree}", f"parent {self.base}", *header_lines, "", "A message", ""])
        path = self.dir / "object.txt"
        path.write_text(text)
        return self.repo.git("hash-object", "-t", "commit", "-w", "--literally", str(path))

    def test_a_commit_without_an_author_or_with_two_or_with_one_that_cannot_be_read_is_refused(self):
        stamp = "1700000000 +0000"
        cases = [([f"committer {OWN_LOGIN} <{OWN}> {stamp}"], "a commit has no author or no committer"),
                 ([f"author {OWN_LOGIN} {OWN} {stamp}", f"committer {OWN_LOGIN} <{OWN}> {stamp}"],
                  "the author line of a commit cannot be read"),
                 ([f"author {OWN_LOGIN} <{OWN}> {stamp}", f"author {OWN_LOGIN} <{OWN}> {stamp}",
                   f"committer {OWN_LOGIN} <{OWN}> {stamp}"], "the author line of a commit cannot be read")]
        for lines, message in cases:
            with self.subTest(message=message):
                sha = self.crafted(lines)
                code, out = self.call("--repo", str(self.repo.root), "--settings", str(self.settings()), "--context",
                                      "own", "--from", self.base, "--head", sha, "--compare-settings", self.base)
                self.assertEqual(code, 1, out)
                self.assertIn(message, out)

    def test_a_difference_that_does_not_keep_its_own_lengths_is_refused(self):
        check = load("check.py")
        for patch in ("diff --git a/x b/x\n@@ -1 -1 +1 @@\n+a\n", "diff --git a/x b/x\n@@ -0,0 +1,2 @@\n+a\n",
                      "diff --git a/x b/x\n@@ -0,0 +1,2 @@\n+a",
                      "diff --git a/x b/x\n@@ -0,0 +1,1 @@\nXa\n", "diff --cc x\n@@@ -1,1 -1,1 +1,1 @@@\n*+a\n"):
            with self.subTest(patch=patch):
                self.assertIsInstance(raised(lambda: list(check.added_lines(patch))),
                                      check.Problem)

    def test_a_list_of_paths_that_does_not_keep_its_shape_is_refused(self):
        check = load("check.py")
        for fields in (["R100", "a"], ["M"], ["A"]):
            with self.subTest(fields=fields):
                self.assertIsInstance(raised(lambda: check.check_paths(check.Checker(None, lambda sha: False), "x",
                                                                         fields)), check.Problem)

    def test_a_raw_list_that_does_not_keep_its_shape_is_refused(self):
        check = load("check.py")
        for fields in (["M", "x"], [":100644 100644 aaa M"], [":100644 100644 " + "a" * 40 + " " + "b" * 40 + " M"],
                       ["100644 100644 " + "a" * 40 + " " + "b" * 40 + " M", "x"], [":100644 100644 aaa M", "x"]):
            with self.subTest(fields=fields):
                self.assertIsInstance(raised(lambda: check.new_blobs(fields)), check.Problem)

    def test_contents_git_cannot_give_are_refused(self):
        check = load("check.py")
        tree = self.repo.git("rev-parse", "HEAD^{tree}")
        for repo, shas in ((str(self.dir / "nowhere"), ["a" * 40]), (str(self.repo.root), ["0" * 40]),
                           (str(self.repo.root), [tree]), (str(self.repo.root), ["x blob 0 extra"])):
            with self.subTest(shas=shas):
                self.assertIsInstance(raised(lambda: check.blob_contents(repo, shas)), check.Problem)

    def test_a_deleted_file_in_another_encoding_asks_for_no_content(self):
        self.repo.commit("Add", files={"z.bin": "D\x00O\x00D\x00".encode() + b"\xff"})
        start = self.repo.head()
        self.repo.commit("Remove", files={}, remove=["z.bin"])
        self.assert_passes(self.run_check(start))

    def test_a_renamed_file_does_not_bring_its_old_lines_in_again(self):
        self.repo.commit("Old", files={"notes.md": f"{TRACKER_CODE}\n" + "".join(f"line {n}\n" for n in range(20))})
        exempt = self.repo.head()
        self.repo.git("mv", "notes.md", "kept.md")
        self.repo.commit("Rename", files={})
        path = self.dir / "settings5.json"
        path.write_text(json.dumps({"exempt_through": exempt, "private_pattern_expected": False, "fork_way_open": False,
                                    "outside_runs_held_since": None}))
        code, out = self.call("--repo", str(self.repo.root), "--settings", str(path), "--context", "own", "--from", exempt,
                              "--head", "HEAD", "--compare-settings", exempt, "--verified-shas", os.devnull)
        self.assertEqual(code, 0, out)

    def test_the_job_s_outputs_that_cannot_be_written_are_refused(self):
        fake = self.fake({ENVIRONMENT_PATH: REVIEWED})
        settings = self.dir / "open.json"
        settings.write_text(json.dumps({"exempt_through": self.base, "private_pattern_expected": False,
                                        "fork_way_open": True, "outside_runs_held_since": "2026-11-27"}))
        code, out = self.call("--fork-way-gate", "--context", "fork-approved", "--settings", str(settings),
                              env={**fake.env, "GITHUB_OUTPUT": str(self.dir)})
        self.assertEqual(code, 1, out)
        self.assertIn("the job's outputs cannot be written", out)

    def test_this_repository_s_own_owner_is_held_in_the_merge_message_as_main_holds_it(self):
        # Main's push holds the whole merge message, the owner's name in it too; the pull request's run reads it ahead
        # the same way, so that the pull request fails first.
        self.repo.commit("A change")
        owner = T.lower() + "-12org"
        event = {"pull_request": {"number": 7, "title": "Fix", "body": "",
                                  "head": {"ref": "fix", "repo": {"owner": {"login": owner}}}},
                 "repository": {"owner": {"login": owner}}}
        path = self.dir / "event-owner.json"
        path.write_text(json.dumps(event))
        code, out = self.call(*self.basic("--event", str(path), "--verified-shas", os.devnull))
        self.assertEqual(code, 1, out)
        self.assertIn("merge commit: tracker code (message line 1)", out)

    def test_a_private_pattern_that_matches_this_repository_s_owner_fails_the_pull_request_first(self):
        self.repo.commit("A change")
        owner = PRIVATE_WORD + "-Org"
        event = {"pull_request": {"number": 7, "title": "Fix", "body": "",
                                  "head": {"ref": "fix", "repo": {"owner": {"login": owner}}}},
                 "repository": {"owner": {"login": owner}}}
        code, out = self.run_check(self.base, event=event, pattern=PRIVATE_PATTERN)
        self.assertEqual(code, 1, out)
        self.assertIn("merge commit: private pattern (message line 1)", out)
        self.assertNotIn(PRIVATE_WORD, out)
        # And main's push of the merge GitHub would make refuses the same line.
        merge = self.repo.commit(f"Merge pull request #7 from {owner}/fix\n\nFix")
        self.assert_fails(self.run_check(self.base, pattern=PRIVATE_PATTERN), merge, "private pattern (message line 1)",
                          hidden=(PRIVATE_WORD,))

    def test_a_branch_whose_name_turns_into_a_path_in_the_merge_message_is_refused(self):
        self.repo.commit("A change")
        event = {"pull_request": {"number": 7, "title": "Fix", "body": "",
                                  "head": {"ref": "Us" "ers/someone/notes", "repo": {"owner": {"login": "SomeOrg"}}}},
                 "repository": {"owner": {"login": "SomeOrg"}}}
        path = self.dir / "event-own.json"
        path.write_text(json.dumps(event))
        code, out = self.call(*self.basic("--event", str(path), "--verified-shas", os.devnull))
        self.assertEqual(code, 1, out)
        self.assertIn("merge commit: local path (message line 1)", out)

    def test_git_s_variables_of_the_calling_process_do_not_steer_the_check(self):
        self.repo.commit("A change")
        code, out = self.call(*self.basic("--verified-shas", os.devnull),
                              env={"GIT_DIR": str(self.dir / "elsewhere"), "GIT_WORK_TREE": str(self.dir),
                                   "GIT_OBJECT_DIRECTORY": str(self.dir / "nowhere")})
        self.assertEqual(code, 0, out)
        self.assertIn("1 commits checked", out)

    def test_settings_of_every_wrong_kind_are_refused_by_name(self):
        good = {"exempt_through": self.base, "private_pattern_expected": False, "fork_way_open": False,
                "outside_runs_held_since": None}
        path = self.dir / "listed.json"
        path.write_text(json.dumps(sorted(good)))
        code, out = self.call("--repo", str(self.repo.root), "--settings", str(path), "--context", "own",
                              "--from", self.base, "--head", "HEAD", "--compare-settings", self.base)
        self.assertEqual(code, 1, out)
        self.assertIn("::error::settings.json does not hold", out)
        for change in ({"exempt_through": 123}, {"fork_way_open": "no"}, {"outside_runs_held_since": 5},
                       {"outside_runs_held_since": "yesterday"}, {"private_pattern_expected": None}):
            with self.subTest(change=change):
                path = self.dir / "wrong.json"
                path.write_text(json.dumps({**good, **change}))
                code, out = self.call("--repo", str(self.repo.root), "--settings", str(path), "--context", "own",
                                      "--from", self.base, "--head", "HEAD", "--compare-settings", self.base)
                self.assertEqual(code, 1, out)
                self.assertIn("::error::settings.json does not hold", out)

    def test_settings_on_the_range_s_start_that_cannot_be_read_are_refused(self):
        for text in ("not json", "[]"):
            with self.subTest(text=text):
                path = self.repo.root / ".github" / "commit-check" / "settings.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                self.repo.git("add", "-f", "--", str(path))
                start = self.repo.commit("Odd settings", files={})
                self.repo.commit("A change")
                code, out = self.call("--repo", str(self.repo.root), "--settings", str(self.settings()), "--context",
                                      "own", "--from", start, "--head", "HEAD", "--compare-settings", start,
                                      "--verified-shas", os.devnull)
                self.assertEqual(code, 1, out)
                self.assertIn("settings: the settings on the range's start cannot be read", out)

    def test_settings_that_stay_as_they_were_pass_whichever_they_are(self):
        for expected in (False, True):
            with self.subTest(expected=expected):
                path = self.repo.root / ".github" / "commit-check" / "settings.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                value = {"exempt_through": self.base, "private_pattern_expected": expected, "fork_way_open": False,
                         "outside_runs_held_since": None}
                path.write_text(json.dumps(value))
                self.repo.git("add", "-f", "--", str(path))
                start = self.repo.commit("Settings", files={})
                self.repo.commit("A change")
                local = self.dir / "same.json"
                local.write_text(json.dumps(value))
                code, out = self.call("--repo", str(self.repo.root), "--settings", str(local), "--context", "own",
                                      "--from", start, "--head", "HEAD", "--compare-settings", start,
                                      "--verified-shas", os.devnull,
                                      env={"COMMIT_CHECK_PRIVATE_PATTERN": PRIVATE_PATTERN})
                self.assertEqual(code, 0, out)

    def test_an_event_that_cannot_be_read_is_refused_by_name(self):
        self.repo.commit("A change")
        cases = [(None, "the event cannot be read"), ("not json", "the event cannot be read"),
                 (json.dumps({"issue": {}}), "the event names no pull request"),
                 (json.dumps({"pull_request": {"title": "x", "head": {"ref": 5}}}), "the event's pull request cannot be read")]
        for text, message in cases:
            with self.subTest(message=message):
                path = self.dir / "event-case.json"
                if path.exists():
                    path.unlink()
                if text is not None:
                    path.write_text(text)
                code, out = self.call(*self.basic("--event", str(path), "--verified-shas", os.devnull))
                self.assertEqual(code, 1, out)
                self.assertIn(message, out)

    def test_a_pull_request_without_a_description_or_without_a_title_passes(self):
        self.repo.commit("A change")
        for pull in ({"title": "Fix the notes", "body": None}, {"title": None, "body": "Plain words."}):
            with self.subTest(pull=pull):
                path = self.dir / "event-none.json"
                path.write_text(json.dumps({"pull_request": {"number": 7, **pull, "head": {"ref": "notes"}}}))
                code, out = self.call(*self.basic("--event", str(path), "--verified-shas", os.devnull))
                self.assertEqual(code, 0, out)

    def test_the_count_of_problems_is_printed(self):
        self.repo.commit(f"One ({TRACKER_CODE})")
        self.repo.commit("Two", author=("someone", PERSONAL), committer=("someone", PERSONAL))
        code, out = self.call(*self.basic("--verified-shas", os.devnull))
        self.assertEqual(code, 1, out)
        self.assertIn("\n3 problems\n", out)

    def test_a_wrong_call_prints_a_fixed_message(self):
        code, out = self.call("--settings", str(self.settings()), "--context", "fork")
        self.assertEqual(code, 2, out)
        self.assertIn("::error::the check was not called as its workflows call it", out)

    def test_something_the_check_does_not_know_stops_it_with_a_fixed_message(self):
        check = load("check.py")

        def odd(args):
            raise RuntimeError("made up " + MARKER)

        import contextlib
        import io
        printed = io.StringIO()
        real = check.run
        check.run = odd
        try:
            with contextlib.redirect_stdout(printed):
                code = check.main(["--settings", "x", "--context", "own"])
        finally:
            check.run = real
        self.assertEqual(code, 1)
        self.assertIn("::error::the check stopped on something it does not know", printed.getvalue())
        self.assertNotIn(MARKER, printed.getvalue())

    def test_a_list_of_signed_commits_that_cannot_be_read_is_refused(self):
        code, out = self.call(*self.basic("--verified-shas", str(self.dir)))
        self.assertEqual(code, 1, out)
        self.assertIn("the list of signed commits cannot be read", out)

    def test_the_text_check_needs_an_event(self):
        code, out = self.call("--settings", str(self.settings()), "--context", "own", "--text-only")
        self.assertEqual(code, 1, out)
        self.assertIn("--text-only needs --event", out)

    def test_a_check_of_commits_needs_its_start_and_its_head(self):
        for drop in ("--from", "--head"):
            with self.subTest(drop=drop):
                args = self.basic()
                index = args.index(drop)
                del args[index:index + 2]
                code, out = self.call(*args)
                self.assertEqual(code, 1, out)
                self.assertIn("the check needs --from, --head and --compare-settings", out)

    def test_the_way_for_forks_is_asked_about_only_on_main_s_push(self):
        self.repo.commit("A change")
        fake = self.fake({})
        code, out = self.run_check(self.base, open_way=True, held=None, env_extra=fake.env)
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.asked, [])

    def test_a_push_of_a_branch_with_no_new_commit_passes(self):
        code, out = self.run_check(self.base, self.base)
        self.assertEqual(code, 0, out)
        self.assertIn("0 commits checked", out)


class ApiTest(unittest.TestCase):
    """How the check asks GitHub: with the token when there is one, again after a failed answer, not again after an
    answer that says no."""

    def ask(self, answers, token="made-up", question=("pull", "x", 1)):
        check = load("check.py")
        self.assertTrue(hasattr(check, "ANSWERS"), "one table of the questions and their answers")
        fake = FakeGitHub({})
        self.addCleanup(fake.close)
        sequence = list(answers)
        headers = []

        class Handler(fake.server.RequestHandlerClass):
            def do_GET(self):
                headers.append(self.headers.get("Authorization"))
                respond(self, sequence.pop(0) if len(sequence) > 1 else sequence[0])

        fake.server.RequestHandlerClass = Handler
        saved = {key: os.environ.get(key) for key in fake.env}
        os.environ.update({**fake.env, "GITHUB_TOKEN": token})
        sleep = check.time.sleep
        self.waits = []
        check.time.sleep = self.waits.append
        self.check = check
        try:
            try:
                return check.api_get(*question), headers
            except check.Problem as problem:
                return str(problem), headers
            except Exception as error:  # a fault of the check's own: an outcome the test's assertion reads
                return f"raised {type(error).__name__}", headers
        finally:
            check.time.sleep = sleep
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def test_a_failed_answer_is_asked_five_times_in_all_with_waits_of_two_five_ten_and_twenty_seconds(self):
        answer, asked = self.ask([502])
        self.assertEqual(answer, "GitHub's API did not answer")
        self.assertEqual(len(asked), 5)
        self.assertEqual(self.waits, [2, 5, 10, 20])
        answer, asked = self.ask([500, 503, PULL])
        self.assertEqual(answer, PULL_VALUE)
        self.assertEqual(len(asked), 3)
        self.assertEqual(self.waits, [2, 5])
        answer, asked = self.ask([PULL])
        self.assertEqual(self.waits, [])

    def test_the_wait_between_tries_is_put_back_after_the_test(self):
        import time as clock
        before = clock.sleep
        self.ask([502])
        self.assertIs(clock.sleep, before)

    def test_the_token_is_sent_when_there_is_one_and_not_otherwise(self):
        self.assertEqual(self.ask([PULL])[1], ["Bearer made-up"])
        self.assertEqual(self.ask([PULL], token="")[1], [None])

    def test_too_many_requests_is_no_answer_and_is_asked_again(self):
        answer, asked = self.ask([429, PULL])
        self.assertEqual((answer, len(asked)), (PULL_VALUE, 2))
        answer, asked = self.ask([429])
        self.assertEqual((answer, len(asked)), ("GitHub's API did not answer", 5))

    def test_a_rate_limit_or_a_refused_token_is_no_answer(self):
        # A 403 is never taken as "nothing there": GitHub's secondary rate limits answer 403 with no header that says
        # so, and none of the check's questions expects a 403.
        for answer in ((403, {"X-RateLimit-Remaining": "0"}), (403, {"Retry-After": "60"}),
                       (403, {"X-RateLimit-Remaining": "4000"}), 403, 401):
            with self.subTest(answer=answer):
                said, asked = self.ask([answer])
                self.assertEqual((said, len(asked)), ("GitHub's API did not answer", 5))

    def test_an_answer_that_says_no_is_not_asked_again(self):
        for code in (404,):
            with self.subTest(code=code):
                answer, asked = self.ask([code])
                self.assertIsNone(answer)
                self.assertEqual(len(asked), 1)

    def test_a_failed_answer_is_asked_again(self):
        for code in (500, 502, 429):
            with self.subTest(code=code):
                answer, asked = self.ask([code, PULL])
                self.assertEqual(answer, PULL_VALUE)
                self.assertEqual(len(asked), 2)

    def test_an_environment_is_believed_to_wait_only_for_a_named_reviewer(self):
        # GitHub's object, answered by a stand-in for GitHub: an answer the row cannot read is no answer, never a
        # verdict either way.
        rule = {"type": "required_reviewers", "reviewers": [{"type": "User", "reviewer": {"login": "made-up"}}]}
        cases = [({"name": "private-check", "protection_rules": ["x"]}, SILENT[9:]),
                 ({"name": "private-check", "protection_rules": [{"type": "required_reviewers", "reviewers": "someone"}]},
                  SILENT[9:]),
                 ({"name": "private-check", "protection_rules": [rule, "junk"]}, SILENT[9:]),
                 ({"name": "private-check", "protection_rules": [{"type": "required_reviewers", "reviewers": [None]}]},
                  SILENT[9:]),
                 ({"name": "private-check", "protection_rules": [
                     {"type": "required_reviewers", "reviewers": [{"type": "User", "reviewer": {"login": ""}}]}]},
                  SILENT[9:]),
                 ({"name": "private-check", "protection_rules": [{"type": "branch_policy", "reviewers": [{"type": "User"}]}]},
                  False),
                 ({"name": "private-check", "protection_rules": [{"type": "required_reviewers", "reviewers": []}]}, False),
                 (404, False), (REVIEWED, True)]
        for answer, expected in cases:
            with self.subTest(answer=answer):
                check = load("check.py")
                fake = FakeGitHub({ENVIRONMENT_PATH: answer})
                self.addCleanup(fake.close)
                saved = {key: os.environ.get(key) for key in fake.env}
                os.environ.update(fake.env)
                sleep = check.time.sleep
                check.time.sleep = lambda seconds: None
                try:
                    try:
                        outcome = check.environment_waits_for_a_named_reviewer()
                    except check.Problem as problem:
                        outcome = str(problem)
                finally:
                    check.time.sleep = sleep
                    for key, value in saved.items():
                        if value is None:
                            os.environ.pop(key, None)
                        else:
                            os.environ[key] = value
                self.assertEqual(outcome, expected)

    def test_reviewers_of_a_rule_of_another_type_are_not_counted(self):
        # A stand-in for the row: the verdict counts reviewers only of a rule of the type that names them, whatever
        # the row gives beside them.
        check = load("check.py")
        real = check.api_get
        check.api_get = lambda *args, **kwargs: (("branch_policy", (("User", "made-up"),)),)
        try:
            outcome = raised(lambda: self.assertFalse(check.environment_waits_for_a_named_reviewer()))
        finally:
            check.api_get = real
        self.assertIsNone(outcome)


class AnswerTest(unittest.TestCase):
    """A verdict about GitHub comes only from a 200 of the expected type that names what was asked, or from a 404 in
    GitHub's JSON error shape; everything else is no answer, asked again, and ends in the fixed message."""

    ask = ApiTest.ask
    SHA = "a" * 40
    ROWS = {
        "commit": ((SHA,), {"sha": SHA, "commit": {"verification": {"verified": True}, "committer": {"email": GITHUB}}},
                   (True, GITHUB),
                   [{"sha": "b" * 40, "commit": {"verification": {"verified": True}, "committer": {"email": GITHUB}}},
                    {"sha": SHA, "commit": {"verification": "x", "committer": {"email": GITHUB}}},
                    {"sha": SHA, "commit": {"verification": {"verified": True}, "committer": {"email": 5}}},
                    {"sha": SHA, "commit": "x"},
                    {"sha": SHA, "commit": {"verification": {"verified": "yes"}, "committer": {"email": GITHUB}}},
                    {"sha": SHA, "commit": {"verification": {"verified": True}}}, {"sha": SHA}, [], None]),
        "user": (("someone",), {"login": "SomeOne", "id": 7, "name": None}, ("SomeOne", 7, None),
                 [{"login": "another", "id": 7, "name": None}, {"login": "someone", "id": True, "name": None},
                  {"login": "someone", "id": "7", "name": None}, {"login": 5, "id": 7, "name": None},
                  {"login": "someone", "id": 7, "name": 5}, {"id": 7}, []]),
        "environment": (("private-check",), REVIEWED, REVIEWED_VALUE,
                        [{"name": "another", "protection_rules": []}, {"name": "private-check", "protection_rules": "x"},
                         {"name": "private-check"}, [],
                         {"name": "private-check", "protection_rules": REVIEWED["protection_rules"] + ["junk"]},
                         {"name": "private-check", "protection_rules": [{"type": "required_reviewers",
                                                                         "reviewers": [None]}]}]),
        "pull": ((1,), PULL, PULL_VALUE, [{**PULL, "number": 2}, {**PULL, "number": "1"}, {**PULL, "draft": None},
                                          {**PULL, "changed_files": True}, {**PULL, "base": {}},
                                          {**PULL, "base": {"ref": 5}}, {**PULL, "base": "main"}, {"number": 1}, [],
                                          {**PULL, "number": True}, {**PULL, "number": 1.0}]),
        "files": ((None,), [{"filename": "a", "status": "added"}, {"filename": "b", "status": "renamed",
                                                                    "previous_filename": "c"}],
                  (("a", "added", None), ("b", "renamed", "c")),
                  [{}, None, "x", [{"filename": "a"}], [{"filename": "a", "status": "added"}, "junk"],
                   [{"filename": 5, "status": "added"}], [{"filename": "a", "status": 5}],
                   [{"filename": "a", "status": "renamed", "previous_filename": 5}]]),
        "folder": ((None,), [{"name": "a", "type": "dir"}], (("a", "dir"),),
                   [{}, None, [{"name": "a"}], [{"name": 5, "type": "dir"}], [{"name": "a", "type": 5}], ["junk"],
                    [{"name": "a", "type": "dir"}, "junk"]]),
    }
    NO_ANSWERS = [403, 410, 422, 401, 429, 500, ("html", 404), (404, {"Content-Type": "application/json"}, {"x": 1}),
                  (404, {"Content-Type": "text/plain"}, {"message": "Not Found"}), ("redirect", "/elsewhere"),
                  ("text", "<html>gateway</html>"),
                  (410, {"Content-Type": "application/json"}, {"message": "Gone"}),
                  (404, {"Content-Type": "application/json", "Retry-After": "60"}, {"message": "Not Found"}),
                  (404, {"Content-Type": "application/json", "X-RateLimit-Remaining": "0"}, {"message": "Not Found"}),
                  (404, {"Content-Type": "application/json"}, ["Not Found"]), ("raw", 404, "{not json"),
                  (203, {"Content-Type": "application/json"}, PULL), ("text", json.dumps(PULL)),
                  (404, {"Content-Type": "application/json"}, {"message": 5}),
                  # the content type is the media type itself, not the letters "json" anywhere in it
                  (200, {"Content-Type": "text/x-json"}, PULL), (200, {"Content-Type": "application/jsonp"}, PULL),
                  (200, {"Content-Type": "application/vnd.github+json"}, PULL),
                  (200, {"Content-Type": "text/plain; note=application/json"}, PULL),
                  (404, {"Content-Type": "text/x-json"}, {"message": "Not Found"}),
                  (404, {"Content-Type": "application/problem+json"}, {"message": "Not Found"})]

    def test_each_question_takes_only_its_own_answer(self):
        for question, (subject, good, value, bad) in self.ROWS.items():
            with self.subTest(question=question, answer="good"):
                self.assertEqual(self.ask([good], question=(question, "x", *subject))[0], value)
            for answer in bad:
                with self.subTest(question=question, answer=answer):
                    said, asked = self.ask([answer], question=(question, "x", *subject))
                    self.assertEqual((said, len(asked)), ("GitHub's API did not answer", 5))

    def test_only_github_s_404_object_is_nothing_there(self):
        said, asked = self.ask([404])
        self.assertEqual((said, len(asked)), (None, 1))
        for answer in self.NO_ANSWERS:
            with self.subTest(answer=answer):
                said, asked = self.ask([answer])
                self.assertEqual((said, len(asked)), ("GitHub's API did not answer", 5))

    def test_the_media_type_of_json_is_taken_with_or_without_parameters(self):
        for value in ("application/json", "application/json; charset=utf-8", "application/json;charset=UTF-8"):
            with self.subTest(value=value):
                self.assertEqual(self.ask([(200, {"Content-Type": value}, PULL)])[0], PULL_VALUE)
                said, asked = self.ask([(404, {"Content-Type": value}, {"message": "Not Found"})])
                self.assertEqual((said, len(asked)), (None, 1))

    def test_a_redirect_is_not_followed(self):
        said, asked = self.ask([("redirect", "/elsewhere"), PULL])
        self.assertEqual(said, PULL_VALUE)
        self.assertEqual(len(asked), 2)  # asked again at the address it asked, never at the redirect's

    def test_the_budget_is_full_again_at_each_run_of_the_check_in_one_process(self):
        check = load("check.py")
        check.API_SPENT["deadline"] = 0.0  # a run before this one spent it
        args = ["--fork-way-gate", "--context", "fork-approved", "--settings", os.devnull]
        try:
            in_process(check.main, args, {}, check)
        except Exception:
            pass
        self.assertIsNone(check.API_SPENT["deadline"])


class ForkPathsEdgeTest(ForkPathsCase):
    """The check of a fork's paths refuses what it cannot read completely, and says so."""

    def test_a_wrong_call_is_refused(self):
        for args in (["--number", "x", "--base-sha", "a" * 40], ["--number", "7", "--base-sha", "z"], ["--number", "7"]):
            with self.subTest(args=args):
                done = subprocess.run([sys.executable, "-I", str(FORK_PATHS), *args], capture_output=True, text=True,
                                      env=clean_env(), timeout=120)
                self.assertEqual(done.returncode, 2, done.stdout)
                self.assertIn("::error::the check of a fork's paths was not called as its workflow calls it", done.stdout)

    def test_a_listing_or_a_page_that_cannot_be_read_is_refused_by_name(self):
        for answers in ({"/repos/made-up/repo/pulls/7": 404}, {"/repos/made-up/repo/pulls/7/files?per_page=100&page=1": 404},
                        {"/repos/made-up/repo/contents/bench/tests?ref=main": 404},
                        {"/repos/made-up/repo/pulls/7/files?per_page=100&page=1": 500},
                        {"/repos/made-up/repo/contents/bench/tasks?ref=main": 404}):
            with self.subTest(answers=answers):
                code, out = self.run_paths([self.entry("README.md")], extra_answers=answers, quick=True)
                self.assertEqual(code, 1, out)
                self.assertTrue("could not be read completely" in out or SILENT in out, out)

    def test_a_pull_request_that_touches_no_closed_path_is_told_so(self):
        code, out = self.run_paths([self.entry("README.md")], extra_answers={
            "/repos/made-up/repo/contents/bench/tests?ref=main": [{"name": "test_judge.py", "type": "file"}]})
        self.assertEqual(code, 0, out)
        self.assertIn("touches no path that the working rules close", out)

    def test_every_page_of_the_list_of_paths_is_read(self):
        first = [self.entry(f"docs/n{index:03}.md") for index in range(100)]
        pull = {"number": 7, "changed_files": 101, "draft": False, "base": {"ref": "main"}}
        code, out = self.run_paths(first, pull=pull, extra_answers={
            "/repos/made-up/repo/pulls/7/files?per_page=100&page=2": [self.entry(".github/x.yml")]})
        self.assertEqual(code, 1, out)
        self.assertIn(".github/", out)

    def test_a_new_task_folder_is_known_by_the_folders_of_the_listing_only(self):
        added = [self.entry("bench/tasks/brand-new-task/task.toml", "added")]
        listing = [{"name": "brand-new-task", "type": "file"}]
        code, out = self.run_paths(added, tasks=listing)
        self.assertEqual(code, 0, out)
        full = [{"name": "brand-new-task", "type": "file"}] + [{"name": f"t{index}", "type": "dir"} for index in range(999)]
        code, out = self.run_paths(added, tasks=full)
        self.assertEqual(code, 1, out)

    def test_a_renamed_entry_without_its_old_name_and_a_type_no_row_knows_never_pass(self):
        moved = [{"filename": "docs/moved.md", "status": "renamed"}]  # in truth moved out of a closed folder
        code, out = self.run_paths(moved, quick=True)
        self.assertEqual(code, 1, out)
        self.assertNotIn("touches no path that the working rules close", out)
        added = [self.entry("bench/tasks/only-on-main/notes.txt", "added")]  # a task main holds, not this checkout
        code, out = self.run_paths(added, tasks=[{"name": "only-on-main", "type": "Dir"}], quick=True)
        self.assertEqual(code, 1, out)
        self.assertNotIn("touches no path that the working rules close", out)

    def test_something_it_does_not_know_stops_it_with_a_fixed_message(self):
        paths = load("fork_paths.py")
        real = paths.judge

        def odd(number, base):
            raise RuntimeError("made up " + MARKER)

        import contextlib
        import io
        printed = io.StringIO()
        paths.judge = odd
        try:
            with contextlib.redirect_stdout(printed):
                code = paths.main(["--number", "7", "--base-sha", "a" * 40])
        finally:
            paths.judge = real
        self.assertEqual(code, 1)
        self.assertIn("::error::the check of a fork's paths stopped on something it does not know", printed.getvalue())
        self.assertNotIn(MARKER, printed.getvalue())


def judge_of(check, secret):
    """The judge's outcome for one secret: the compiled pattern, or what it raised."""
    os.environ["COMMIT_CHECK_PRIVATE_PATTERN"] = secret
    try:
        return check.judge_secret("COMMIT_CHECK_PRIVATE_PATTERN")
    except Exception as error:  # noqa: BLE001
        return error
    finally:
        os.environ.pop("COMMIT_CHECK_PRIVATE_PATTERN", None)


def one_part(codes):
    """The matcher of one part that holds exactly these code points, compiled by itself from a tree made here, with
    the search's flags: a character written out, or a set of ranges, a code point standing alone in a set written as a
    range of one (on some Python a set does not match its members written by themselves)."""
    import re._compiler as compiler
    import re._parser as parser
    state = parser.State()
    state.flags = re.IGNORECASE | re.UNICODE
    if len(codes) == 1:
        node = (parser.LITERAL, codes[0])
    else:
        items, first = [], codes[0]
        for before, code in zip(codes, codes[1:] + [None]):
            if code != before + 1:
                items.append((parser.RANGE, (first, before)))
                first = code
        node = (parser.IN, items)
    return compiler.compile(parser.SubPattern(state, [node]), re.IGNORECASE)


def matched_to(codes, every):
    """For each of these code points, every other code point that the matcher of it written out matches, found by
    halving: a set that holds half of them is tried only on what its whole matched, down to one code point, which is
    tried by itself. No table of the language is read."""
    found = {}
    stack = [(codes, every)]
    while stack:
        part, text = stack.pop()
        hits = one_part(part).findall(text)
        if len(part) == 1:
            others = [ord(ch) for ch in hits if ord(ch) != part[0]]
            if others:
                found[part[0]] = others
            continue
        inner = "".join(hits)
        stack.append((part[:len(part) // 2], inner))
        stack.append((part[len(part) // 2:], inner))
    return found


class SweepTest(unittest.TestCase):
    """The judge asks the matcher: a part of the secret that matches one character is taken only when every code
    point it matches has a copy of one character that the part matches, that keeps itself, and of one kind with it."""

    def setUp(self):
        self.check = load("check.py")

    def refused(self, secret, check=None):
        check = check or self.check
        outcome = judge_of(check, secret)
        return isinstance(outcome, check.Problem) and str(outcome) == check.FORM

    def test_a_character_the_search_matches_to_a_mark_the_copy_takes_out_stops_the_run(self):
        # GREEK SMALL LETTER IOTA and its capital: when case is ignored they match COMBINING GREEK YPOGEGRAMMENI,
        # which the copy takes out.
        for secret in ("\u03b9", "\u0399", "zorb\u03b9", "[a\u03b9]", "[\u03b8-\u03ba]", "\\u03b9", "\\U00000399",
                       "\\N{GREEK SMALL LETTER IOTA}", "(?:\u03b9|x)latt", "[\\s\u0399]"):
            with self.subTest(secret=secret.encode("unicode_escape").decode()):
                self.assertTrue(self.refused(secret))
        for secret in ("\u03b8\u03ba", "[\u03b8\u03ba]", "zorb[\\s.-]?latt", "[a-z]\\d"):  # what must still be taken
            with self.subTest(secret=secret.encode("unicode_escape").decode()):
                self.assertTrue(hasattr(judge_of(self.check, secret), "search"))

    def test_each_condition_on_a_matched_code_point_refuses_by_itself(self):
        check = self.check
        kelvin = chr(0x212A)
        real = check.normalise
        for secret, copy, refuses in (
                ("k", "K", "its copy is not its own copy"),
                ("k", "z", "the part does not match its copy"),
                ("[k-]", "-", "its copy is of another kind than it"),
                ("k", None, "it is of a kind the part does not hold")):
            with self.subTest(refuses=refuses):
                check.normalise = lambda text, words=False: copy if text == kelvin and copy else real(text, words)
                saved = getattr(check, "WORD_ASKED", None)
                if copy is None:  # the matcher's kinds told otherwise than the judge counts the character written out
                    check.WORD_ASKED = re.compile("[^k" + kelvin + "K]")
                try:
                    self.assertTrue(self.refused(secret))
                finally:
                    check.normalise = real
                    if saved is None:
                        vars(check).pop("WORD_ASKED", None)
                    else:
                        check.WORD_ASKED = saved
        self.assertTrue(hasattr(judge_of(check, "k"), "search"))

    def test_a_range_whose_last_member_alone_is_refused_stops_the_run(self):
        self.assertTrue(self.refused("[\u00fe-\u00ff]x"))
        # its copy is a member of the same range, so only the list of what is taken refuses it
        self.assertTrue(self.refused("[" + chr(0x0430) + "-" + chr(0x0439) + "]x"))
        self.assertTrue(hasattr(judge_of(self.check, "[" + chr(0x0430) + "-" + chr(0x0438) + "]x"), "search"))
        self.assertTrue(hasattr(judge_of(self.check, "[\u00de\u00fe]x"), "search"))  # THORN, by itself, is taken

    def test_every_character_written_out_is_judged_as_the_matcher_takes_it(self):
        import unicodedata
        check = self.check
        version = f"Python {sys.version.split()[0]}, Unicode {unicodedata.unidata_version}"
        every = "".join(map(chr, range(0x110000)))
        taken = [code for code in range(0x110000) if check.accepted(chr(code))]  # what the character itself allows
        partners = matched_to(taken, every)
        self.assertIn(0x212A, partners[ord("k")], version)  # KELVIN SIGN: what case alone does not show
        seconds = {ch for code in range(0x110000) for ch in unicodedata.normalize("NFD", chr(code))[1:]}
        space, word = re.compile(r"\s"), re.compile(r"\w")

        def kind(ch):
            return "space" if space.fullmatch(ch) else "word" if word.fullmatch(ch) else "other"

        def keeps_itself(ch):
            parts = unicodedata.normalize("NFD", ch)
            return len(ch) == 1 and check.normalise(ch) == ch and all(unicodedata.combining(p) == 0 for p in parts) \
                and parts[0] not in seconds

        def refuses(secret, named):
            """Whether a secret of one part must be refused, from what the matcher, asked with that same secret over
            every code point, matches: every character it names, with its small letter and its capital; and every
            code point it matches with a copy that keeps itself, that it matches, of the code point's kind and of a
            kind it names."""
            matched = {ord(hit) for hit in re.compile(secret, re.IGNORECASE).findall(every)}
            if any(len(chr(one).lower()) != 1 or len(chr(one).upper()) != 1 for one in named):
                return True
            letters = {code for one in named for code in (one, ord(chr(one).lower()), ord(chr(one).upper()))}
            kinds = {kind(chr(one)) for one in named}
            return not letters <= matched or not all(
                keeps_itself(copy) and ord(copy) in matched and kind(chr(code)) == kind(copy) and kind(copy) in kinds
                for code, copy in ((code, check.normalise(chr(code))) for code in matched))

        def escaped(code):
            return f"\\U{code:08x}"

        def members(codes):
            return "[" + "".join(map(escaped, codes)) + "]"

        def ranges(codes):
            runs, first = [], codes[0]
            for before, code in zip(codes, codes[1:] + [None]):
                if code != before + 1:
                    runs.append(escaped(first) + "-" + escaped(before))
                    first = code
            return "[" + "".join(runs) + "]"
        wrong, counts = [], {}

        def judged(form, secret, named, name=None, split=None, expected=None, tried_here=None):
            refused = self.refused(secret)
            tried = counts.setdefault(form, [0, 0])
            many = len(named) if tried_here is None else tried_here
            tried[0], tried[1] = tried[0] + many, tried[1] + (many if refused else 0)
            if refused == (refuses(secret, named) if expected is None else expected):
                return
            if split and len(named) > 1:  # split until the code point is named
                for half in (named[:len(named) // 2], named[len(named) // 2:]):
                    judged(form + " (split)", split(half), half, split=split)
            else:
                wrong.append(f"{name or ', '.join(f'U+{code:04X}' for code in named)}: {form}")
        cased = sorted(partners)  # every taken character that has another letter case
        other = 0x4E00  # neither any of them nor another letter case of one: matched to itself alone
        self.assertNotIn(other, set(cased) | {code for codes in partners.values() for code in codes}, version)
        def alone(code):
            """Whether a character by itself must be refused, from what a matcher of that character by itself matches
            over every code point, made once here (not what a set or a range matched)."""
            matched = {ord(hit) for hit in re.compile(re.escape(chr(code)), re.IGNORECASE).findall(every)}
            if len(chr(code).lower()) != 1 or len(chr(code).upper()) != 1:
                return True
            letters = {code, ord(chr(code).lower()), ord(chr(code).upper())}
            return not letters <= matched or not all(
                keeps_itself(copy) and ord(copy) in matched and kind(chr(one)) == kind(copy) == kind(chr(code))
                for one, copy in ((one, check.normalise(chr(one))) for one in matched))
        by_itself = {code: alone(code) for code in cased}
        for code in cased:
            judged("by itself", re.escape(chr(code)), [code], expected=by_itself[code])
            judged("a member by itself beside another", members([code, other]), [code, other], tried_here=1)
        kept = [code for code in cased if not by_itself[code]]
        judged("inside a range, in one set of ranges", ranges(kept), kept, split=ranges)
        for low, high in ((0x0398, 0x0399), (0x0399, 0x039A), (0x0399, 0x0399), (0x03B8, 0x03B9), (0x03B9, 0x03BA),
                          (0x03B9, 0x03B9)):  # around the two characters of the fifth finding
            judged("inside a range around the fifth finding", "[" + escaped(low) + "-" + escaped(high) + "]",
                   list(range(low, high + 1)))
        judged("all with another letter case, in one set of members", members(kept), kept,
               name="all with another letter case")
        rest = sorted(set(taken) - set(cased))  # matched to themselves alone
        basic = [code for code in rest if code < 0x10000]  # outside the basic plane, as members: 96 s, not tried
        judged("without another letter case, in the basic plane, in one set of members", members(basic), basic,
               name="all without, in the basic plane")
        judged("without another letter case, in one set of ranges", ranges(rest), rest, name="all without")
        for form, (tried, refused) in counts.items():
            print(f"{form}: {tried} characters tried, {refused} refused ({version})")
        self.assertEqual(wrong, [], version)

    def test_a_part_that_does_not_match_all_it_names_stops_the_run(self):
        import re._compiler as compiler
        import re._parser as parser
        real = compiler.compile

        def refused_with(secret, stand_ins):
            """The judge of a fresh check (what it asks once in a run is asked again), each part named in stand_ins
            compiled from another pattern in its place: a matcher that lacks what the part should match."""
            check = load("check.py")

            def compiling(pattern, flags=0):
                if isinstance(pattern, parser.SubPattern) and len(pattern.data) == 1:
                    for node, instead, its_flags in stand_ins:
                        if pattern.data[0] == node:
                            return re.compile(instead, its_flags)
                return real(pattern, flags)
            compiler.compile = compiling
            try:
                return self.refused(secret, check)
            finally:
                compiler.compile = real

        def node(text):
            return parser.parse(text, re.IGNORECASE).data[0]
        ideographic_space = re.escape(chr(0x3000))
        arabic_zero = re.escape(chr(0x0660))  # ARABIC-INDIC DIGIT ZERO
        for lacks, secret, stand_ins in (
                ("a character by itself", "kz", [(node("k"), "x", re.IGNORECASE)]),
                ("the other letter case of a character by itself", "kz", [(node("k"), "k", 0)]),
                ("a member of a set", "[kq]z", [(node("[kq]"), "k", re.IGNORECASE)]),
                ("a code point of a range", "[a-c]z", [(node("[a-c]"), "[ac]", re.IGNORECASE)]),
                ("the last code point of a range", "[a-c]z", [(node("[a-c]"), "[ab]", re.IGNORECASE)]),
                ("a code point of a class inside a set", "[\\sk]z",
                 [(node("[\\sk]"), "(?!" + ideographic_space + ")[\\sk]", re.IGNORECASE)]),
                ("a code point of a class of digits inside a set", "[\\dk]z",
                 [(node("[\\dk]"), "(?!" + arabic_zero + ")[\\dk]", re.IGNORECASE)]),
                ("the space, by \\s by itself", "[\\sk]z", [(node("\\s"), "(?! )\\s", re.IGNORECASE)]),
                ("a digit, by \\d by itself", "[\\sk]z", [(node("\\d"), "[1-9]", re.IGNORECASE)]),
                ("nothing it names, but a code point that is a second", "z-",
                 [(node("-"), "[-" + re.escape(chr(0x09BE)) + "]", re.IGNORECASE)]),
                ("nothing: a negated set, refused by the list before the matcher is asked", "[^kq]z",
                 [(node("[^kq]"), "[kq]", re.IGNORECASE)]),
                ("nothing: a set that holds another class, refused by the list before the matcher is asked", "[k\\w]z",
                 [(node("[k\\w]"), "[k]", re.IGNORECASE), (node("\\w"), "[k]", re.IGNORECASE)])):
            with self.subTest(lacks=lacks):
                if not lacks.startswith("nothing: "):  # a negated set is refused by itself, with any matcher
                    self.assertFalse(refused_with(secret, []))
                self.assertTrue(refused_with(secret, stand_ins))
        # a secret that holds no class is not asked about the classes
        self.assertFalse(refused_with("kz", [(node("\\d"), "[1-9]", re.IGNORECASE), (node("\\s"), "(?! )\\s", re.IGNORECASE)]))

    def test_a_secret_is_refused_exactly_when_the_matcher_does_not_match_all_it_names(self):
        every = "".join(map(chr, range(0x110000)))
        for secret, named in (("[\\U00010400\\U00010401]", (0x10400, 0x10401)), ("[\\U00010400a]", (0x10400, ord("a"))),
                              ("\\U00010400|\\U00010401", (0x10400, 0x10401))):
            with self.subTest(secret=secret):
                matched = {ord(hit) for hit in re.compile(secret, re.IGNORECASE).findall(every)}
                letters = {code for one in named for code in (one, ord(chr(one).lower()), ord(chr(one).upper()))}
                self.assertEqual(self.refused(secret), not letters <= matched, sys.version)


class VersionsTest(RepoTestCase):
    """The second form asks git by the two versions of an entry, and in both forms the reader holds what it read
    against git's store: every held line is the result's line there, every line the new version holds more often than
    the old is held at least that often, and no path and number is held twice."""

    def plumb(self, parent, entries, message="A change"):
        """A commit made through git's index alone, on a parent: each path set to a content, or taken out (None)."""
        env = {**clean_env(), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_INDEX_FILE":
               str(self.dir / "versions.index"), "GIT_AUTHOR_NAME": OWN_LOGIN, "GIT_AUTHOR_EMAIL": OWN,
               "GIT_COMMITTER_NAME": OWN_LOGIN, "GIT_COMMITTER_EMAIL": OWN}

        def git(*args, data=None):
            done = subprocess.run(["git", *args], cwd=self.repo.root, input=data, capture_output=True, env=env)
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout.decode().strip()
        git("read-tree", parent)
        for path, content in entries.items():
            if content is None:
                git("update-index", "-z", "--index-info", data=b"0 " + b"0" * 40 + b"\t" + path + b"\0")
            else:
                mode, content = content if isinstance(content, tuple) else (b"100644", content)
                blob = git("hash-object", "-w", "--stdin", data=content.encode())
                git("update-index", "-z", "--index-info", data=mode + b" " + blob.encode() + b"\t" + path + b"\0")
        return git("commit-tree", git("write-tree"), "-p", parent, "-m", message)

    def in_process(self, start, head, by_versions):
        check = load("check.py")
        check.BY_ENTRY[0] = by_versions
        args = ["--repo", str(self.repo.root), "--from", start, "--head", head, "--settings", str(self.settings()),
                "--context", "own", "--compare-settings", start, "--verified-shas", os.devnull]
        return in_process(check.main, args, {}, check)

    def findings(self, out, head, prop="tracker code"):
        """The commit's own findings of one property (the range's are read by the same reader)."""
        return [line for line in out.splitlines() if line.startswith(f"commit {head[:12]}: {prop} (")]

    def every_form(self, start, head):
        """The check's outcome through a run as the workflows run it and in this process through each form."""
        yield "run", self.run_check(start, head)
        for by_versions in (False, True):
            yield f"by versions: {by_versions}", self.in_process(start, head, by_versions)

    def test_a_file_renamed_where_its_old_path_becomes_a_folder_is_read_whole(self):
        body = "".join(f"line {n}\n" for n in range(1, 9))
        start = self.plumb(self.base, {b"aaa": body}, "Before")
        for marker in (b"qx", b'q"x'):  # a path git writes quoted in a header takes the second form
            head = self.plumb(start, {marker: "plain\n", b"aaa": None, b"aa0": body + TRACKER_CODE + "\n",
                                      b"aaa/x": "".join(f"x{n}\n" for n in range(1, 12))})
            listed = self.repo.git("diff-tree", "-r", "--no-commit-id", "--name-status", "-M", head)
            self.assertEqual(listed.splitlines()[0].split("\t")[0][:1], "R", listed)
            for form, (code, out) in self.every_form(start, head):
                with self.subTest(marker=marker, form=form):
                    self.assertEqual(code, 1, out)
                    self.assertEqual(self.findings(out, head), [f"commit {head[:12]}: tracker code (file 1, line 9)"])

    def test_a_deleted_file_whose_path_becomes_a_folder_has_each_line_judged_once(self):
        start = self.plumb(self.base, {b"ddd": "old\n"}, "Before")
        for marker in (b"qx", b'q"x'):
            head = self.plumb(start, {marker: "plain\n", b"ddd": None, b"ddd/y": TRACKER_CODE + "\n"})
            for form, (code, out) in self.every_form(start, head):
                with self.subTest(marker=marker, form=form):
                    self.assertEqual(code, 1, out)
                    self.assertEqual(self.findings(out, head), [f"commit {head[:12]}: tracker code (file 2, line 1)"])

    def test_a_file_turned_into_a_link_to_its_own_text_is_read_whole(self):
        # a change of kind whose two versions are the same blob, either way: every line of the new version is read
        for before, after in ((b"100644", b"120000"), (b"120000", b"100644")):
            start = self.plumb(self.base, {b"f.txt": (before, TRACKER_CODE)}, "Before")
            head = self.plumb(start, {b"f.txt": (after, TRACKER_CODE)})
            listed = self.repo.git("diff-tree", "-r", "--no-commit-id", "--raw", head).split()
            self.assertEqual((listed[2] == listed[3], listed[4]), (True, "T"), listed)
            for form, (code, out) in self.every_form(start, head):
                with self.subTest(before=before, form=form):
                    self.assertEqual(code, 1, out)
                    self.assertEqual(self.findings(out, head), [f"commit {head[:12]}: tracker code (file 1, line 1)"])

    def test_a_reader_broken_on_purpose_stops_on_each_of_the_three_identities(self):
        start = self.repo.commit("Before", files={"a.txt": "a1\na2\na3\n", "b.txt": "b1\nb2\nb3\n", "c.txt": "c1\n"})
        head = self.repo.commit("A change", files={"a.txt": "a1\nalpha\na3\n", "b.txt": "b1\nbeta\nb3\n"},
                                remove=("c.txt",))
        swap = {"alpha": "beta", "beta": "alpha"}
        breaks = {
            "a hunk under another path": lambda real: lambda section: (
                (number, swap.get(content, content)) for number, content in real(section)),
            "a section left out": lambda real: lambda section: iter(
                [] if any(content == "alpha" for _, content in real(section)) else list(real(section))),
            "a line held twice": lambda real: lambda section: (
                pair for pair in real(section) for _ in range(2)),
            "a line held at the next number of its file": lambda real: lambda section: (
                (number + 1 if content == "alpha" else number, content) for number, content in real(section)),
            "a line held past its file's end": lambda real: lambda section: (
                (number + 1000 if content == "alpha" else number, content) for number, content in real(section)),
            "a line held under a deleted path": lambda real: lambda section: (
                iter([(1, "c1")]) if "deleted file mode" in section else real(section)),
        }
        for name, broken in breaks.items():
            for by_versions in ((False,) if name == "a line held under a deleted path" else (False, True)):
                with self.subTest(identity=name, by_versions=by_versions):
                    check = load("check.py")
                    check.BY_ENTRY[0] = by_versions
                    check.added_lines = broken(check.added_lines)
                    outcome = raised(lambda: check.check_commit(str(self.repo.root), head,
                                                                check.Checker(None, lambda sha: True)))
                    self.assertIsInstance(outcome, check.Problem)
                    self.assertEqual(str(outcome), "a difference cannot be read")
        self.assertTrue(start)

    def test_the_second_form_asks_by_the_two_versions_and_only_where_they_differ(self):
        check = load("check.py")
        check.BY_ENTRY[0] = True
        start = self.repo.commit("Before", files={"keep.txt": "k1\nk2\n", "same.txt": "s\n", "mode.txt": "m\n",
                                                  "gone.txt": "g\n"})
        self.repo.git("mv", "same.txt", "moved.txt")
        (self.repo.root / "mode.txt").chmod(0o755)
        self.repo.git("add", "mode.txt")
        head = self.repo.commit("A change", files={"keep.txt": f"k1\n{TRACKER_CODE}\nk2\n", "new.txt": "n\n"},
                                remove=("gone.txt",))
        real, asked = check.git_bytes, []

        def counting(repo, *args):
            asked.append(args)
            return real(repo, *args)
        check.git_bytes = counting
        checker = check.Checker(None, lambda sha: True)
        self.assertIsNone(raised(lambda: check.check_commit(str(self.repo.root), head, checker)))
        differences = [args for args in asked if args[0] == "diff" and "--raw" not in args
                       and "--name-status" not in args]
        # one question, for the changed file, by its two versions; none for the added, the moved, the mode or the deleted
        self.assertEqual(len(differences), 1, differences)
        self.assertEqual(differences[0][-1], "--", differences)  # no path is given: before it stand two versions
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{40}", part) for part in differences[0][-3:-1]), differences)
        self.assertEqual([finding for finding in checker.findings if "tracker" in finding],
                         [f"commit {head[:12]}: tracker code (file 2, line 2)"])
        check.git_bytes = lambda repo, *args: b"" if args in differences else real(repo, *args)
        outcome = raised(lambda: check.check_commit(str(self.repo.root), head, check.Checker(None, lambda s: True)))
        self.assertIsInstance(outcome, check.Problem)
        self.assertEqual(str(outcome), "a difference cannot be read")
        self.assertTrue(start)


class PlacesTest(unittest.TestCase):
    """The row is the only reader of GitHub's object: for each question a valid answer written out by hand, and every
    place in it replaced by every kind of JSON value. The places the row reads, and what each must be, are written
    here from GitHub's documentation (for an environment:
    https://docs.github.com/en/rest/deployments/environments#get-an-environment), not taken from the row."""

    SHA = "a" * 40
    KINDS = [None, True, False, 7, 1.5, "made-up text", "", [], {}]
    # question: (what was asked, a valid answer, the row's plain value for it, the places the row reads). A place is a
    # path of keys and list positions ("*": every position); "names" is a field that names what was asked, "list" a
    # list the row reads, "object" an object it reads in, "kind" a field of a closed set of texts; otherwise the type
    # of a field that names nothing. Every other place is not read.
    VALID = {
        "commit": ((SHA,), {"sha": SHA, "url": "https://example.org/x",
                            "commit": {"verification": {"verified": True, "reason": "valid"},
                                       "committer": {"email": GITHUB, "name": "GitHub"}}},
                   (True, GITHUB),
                   {(): "object", ("sha",): "names", ("commit",): "object", ("commit", "verification"): "object",
                    ("commit", "verification", "verified"): "bool", ("commit", "committer"): "object",
                    ("commit", "committer", "email"): "text"}),
        "user": (("someone",), {"login": "SomeOne", "id": 42, "name": None, "type": "User"}, ("SomeOne", 42, None),
                 {(): "object", ("login",): "names", ("id",): "whole", ("name",): "text or null"}),
        "environment": (("private-check",),
                        {"id": 5, "name": "private-check", "protection_rules": [
                            {"id": 1, "type": "required_reviewers", "prevent_self_review": False, "reviewers": [
                                {"type": "User", "reviewer": {"login": "made-up", "id": 3}},
                                {"type": "Team", "reviewer": {"slug": "made-up-team", "id": 4}}]},
                            {"id": 2, "type": "branch_policy", "reviewers": "not read for this type"}]},
                        (("required_reviewers", (("User", "made-up"), ("Team", "made-up-team"))), ("branch_policy", ())),
                        {(): "object", ("name",): "names", ("protection_rules",): "list",
                         ("protection_rules", "*"): "object", ("protection_rules", "*", "type"): "text",
                         ("protection_rules", 0, "reviewers"): "list", ("protection_rules", 0, "reviewers", "*"): "object",
                         ("protection_rules", 0, "reviewers", "*", "type"): "kind",
                         ("protection_rules", 0, "reviewers", "*", "reviewer"): "object",
                         ("protection_rules", 0, "reviewers", 0, "reviewer", "login"): "text not empty",
                         ("protection_rules", 0, "reviewers", 1, "reviewer", "slug"): "text not empty"}),
        "pull": ((1,), {"number": 1, "changed_files": 0, "draft": False, "title": "x",
                        "base": {"ref": "main", "sha": SHA}, "labels": [{"name": "x"}]},
                 (1, 0, False, "main"),
                 {(): "object", ("number",): "names", ("changed_files",): "whole", ("draft",): "bool",
                  ("base",): "object", ("base", "ref"): "text"}),
        "files": ((None,), [{"filename": "a", "status": "added", "sha": SHA},
                            {"filename": "b", "status": "renamed", "previous_filename": "c"}],
                  (("a", "added", None), ("b", "renamed", "c")),
                  {(): "list", ("*",): "object", ("*", "filename"): "text not empty", (0, "status"): "kind",
                   (1, "status"): "text not empty", (0, "previous_filename"): "old name that may be missing",
                   (1, "previous_filename"): "text not empty"}),
        "folder": ((None,), [{"name": "a", "type": "dir", "path": "x/a"}], (("a", "dir"),),
                   {(): "list", ("*",): "object", ("*", "name"): "text not empty", ("*", "type"): "kind"}),
    }

    @staticmethod
    def fits(kind, value):
        if kind == "bool":
            return isinstance(value, bool)
        if kind == "whole":
            return type(value) is int
        if kind == "text":
            return isinstance(value, str)
        if kind == "text not empty":
            return isinstance(value, str) and value != ""
        if kind == "text or null":
            return value is None or isinstance(value, str)
        if kind == "old name that may be missing":
            return value is None or (isinstance(value, str) and value != "")
        return False

    MAY_BE_MISSING = ("text or null", "old name that may be missing")  # a missing key gives what null gives

    @staticmethod
    def plain(value):
        return type(value) in (str, int, bool, type(None)) or (type(value) is tuple and all(map(PlacesTest.plain, value)))

    @staticmethod
    def role(read, path):
        for place, kind in read.items():
            if len(place) == len(path) and all(want == "*" or want == got for want, got in zip(place, path)):
                return kind
        return None  # not read

    def places(self, value, path=()):
        """Every place of an answer: its path and its value, the answer itself the first."""
        yield path, value
        if isinstance(value, dict):
            for key, inner in value.items():
                yield from self.places(inner, path + (key,))
        elif isinstance(value, list):
            for index, inner in enumerate(value):
                yield from self.places(inner, path + (index,))

    @staticmethod
    def replaced(answer, path, value, append=False):
        answer = json.loads(json.dumps(answer))
        if not path and not append:
            return value
        holder = answer
        for step in path[:-1] if not append else path:
            holder = holder[step]
        if append:
            holder.append(value)
        else:
            holder[path[-1]] = value  # a key the sample does not hold is put in
        return answer

    def setUp(self):
        self.check = load("check.py")

    @staticmethod
    def taken_out(answer, path):
        answer = json.loads(json.dumps(answer))
        holder = answer
        for step in path[:-1]:
            holder = holder[step]
        del holder[path[-1]]
        return answer

    def outcome(self, question, subject, answer):
        """What the asking function gives for one answer of 200 in JSON, through a stand-in for the opener and with no
        wait between the tries."""
        import io
        check = self.check
        body = json.dumps(answer).encode()

        class Answer(io.BytesIO):
            status = 200
            headers = {"Content-Type": "application/json; charset=utf-8"}
        saved = check.OPENER, check.time.sleep, os.environ.get("GITHUB_REPOSITORY")
        check.OPENER = type("Opener", (), {"open": staticmethod(lambda request, timeout: Answer(body))})
        check.time.sleep = lambda seconds: None
        os.environ["GITHUB_REPOSITORY"] = "made-up/repo"
        check.API_SPENT["deadline"] = None
        try:
            return check.api_get(question, "x", *subject)
        except check.Problem as problem:
            return str(problem)
        finally:
            check.OPENER, check.time.sleep = saved[0], saved[1]
            if saved[2] is None:
                os.environ.pop("GITHUB_REPOSITORY", None)
            else:
                os.environ["GITHUB_REPOSITORY"] = saved[2]

    def test_every_place_of_every_answer_by_every_kind_of_value(self):
        for question, (subject, answer, value, read) in self.VALID.items():
            with self.subTest(question=question, answer="valid"):
                self.assertEqual(self.outcome(question, subject, answer), value)
            current = dict(self.places(answer))
            # a place the declaration names that the sample does not hold is reached through the declaration
            declared = [place for place in read if "*" not in place and place and place not in current
                        and place[:-1] in current and isinstance(current[place[:-1]], dict)]
            trials = [(path, kind, False) for path, _ in self.places(answer) for kind in self.KINDS]
            trials += [(path, kind, False) for path in declared for kind in self.KINDS]
            trials += [(path, kind, True) for path, inner in self.places(answer) if isinstance(inner, list)
                       for kind in self.KINDS]
            for path in [path for path, _ in self.places(answer) if path and isinstance(current[path[:-1]], dict)]:
                role = self.role(read, path)  # the key taken out
                if role is None:
                    expected = value
                elif role in self.MAY_BE_MISSING:
                    expected = self.outcome(question, subject, self.replaced(answer, path, None))
                else:
                    expected = SILENT[9:]
                with self.subTest(question=question, path=path, taken_out=True):
                    self.assertEqual(self.outcome(question, subject, self.taken_out(answer, path)), expected)
            for path, kind, append in trials:
                role = self.role(read, path)
                if append:  # one more element: in a list the row reads, it must be read too
                    expected = SILENT[9:] if role == "list" else value
                elif role is None:
                    expected = value  # the place is not read
                elif role in ("object", "names", "kind"):
                    expected = SILENT[9:]  # what was asked, a closed set, or an object holding fields the row reads
                elif role == "list":
                    expected = "another value" if kind == [] else SILENT[9:]
                else:
                    expected = "another value" if self.fits(role, kind) else SILENT[9:]
                with self.subTest(question=question, path=path, kind=kind, append=append):
                    got = self.outcome(question, subject, self.replaced(answer, path, kind, append))
                    if expected == "another value":
                        self.assertTrue(self.plain(got), got)  # plain values the row built, never GitHub's object
                        now = current[path] if path in current else None  # a declared place not in the sample: null
                        if (type(kind), kind) != (type(now), now):  # true == 1 in Python
                            self.assertNotEqual(got, value)  # a read place: another valid value changes the answer
                    else:
                        self.assertEqual(got, expected)

    def test_the_row_of_files_takes_an_old_name_only_by_its_rule(self):
        def files(*entries):
            return self.outcome("files", (None,), list(entries))
        silent = SILENT[9:]
        for entry in ({"filename": "a", "status": "renamed"}, {"filename": "a", "status": "renamed", "previous_filename": None},
                      {"filename": "a", "status": "renamed", "previous_filename": ""},
                      {"filename": "a", "status": "made-up word"}, {"filename": "a", "status": "Renamed"},
                      {"filename": "a", "status": "added", "previous_filename": ""},
                      {"filename": "", "status": "added"}, {"filename": "a", "status": "", "previous_filename": "b"}):
            with self.subTest(entry=entry):
                self.assertEqual(files(entry), silent)
        for status in ("added", "modified", "removed"):  # controls: the three words without an old name
            with self.subTest(status=status):
                self.assertEqual(files({"filename": "a", "status": status}), (("a", status, None),))
        for status in ("renamed", "copied", "made-up word"):  # controls: an old name that is a text
            with self.subTest(status=status, old="b"):
                self.assertEqual(files({"filename": "a", "status": status, "previous_filename": "b"}), (("a", status, "b"),))

    def test_the_row_of_a_folder_takes_two_types_only(self):
        silent = SILENT[9:]
        for entry in ({"name": "a", "type": "Dir"}, {"name": "a", "type": "directory"}, {"name": "a", "type": ""},
                      {"name": "", "type": "dir"}):
            with self.subTest(entry=entry):
                self.assertEqual(self.outcome("folder", (None,), [entry]), silent)
        for kind in ("dir", "file"):  # controls
            with self.subTest(kind=kind):
                self.assertEqual(self.outcome("folder", (None,), [{"name": "a", "type": kind}]), (("a", kind),))

    def test_what_was_asked_is_held_after_its_type(self):
        for question, path, other in (("commit", ("sha",), "b" * 40), ("user", ("login",), "someone-else"),
                                      ("environment", ("name",), "another"), ("pull", ("number",), 2),
                                      ("pull", ("number",), True), ("pull", ("number",), 1.0),
                                      ("environment", ("protection_rules", 0, "reviewers", 0, "reviewer", "login"), ""),
                                      ("environment", ("protection_rules", 0, "reviewers", 1, "reviewer", "slug"), ""),
                                      ("environment", ("protection_rules", 0, "reviewers", 0, "type"), "Organization")):
            subject, answer, _, _ = self.VALID[question]
            with self.subTest(question=question, path=path, other=other):
                self.assertEqual(self.outcome(question, subject, self.replaced(answer, path, other)), SILENT[9:])

    def test_nothing_outside_the_table_reads_github_s_object(self):
        import ast
        found = []
        for name in ("check.py", "fork_paths.py"):
            tree = ast.parse((HERE / name).read_text())
            for function in (node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)):
                def asks(node):
                    return isinstance(node, ast.Call) \
                        and getattr(node.func, "attr", getattr(node.func, "id", "")) == "api_get"

                def root(node):
                    while isinstance(node, (ast.Subscript, ast.Attribute)):
                        node = node.value
                    return node
                answers = set()
                for node in ast.walk(function):
                    if isinstance(node, ast.Assign) and asks(node.value):
                        for target in node.targets:
                            answers |= {one.id for one in ast.walk(target) if isinstance(one, ast.Name)}

                def answered(node):
                    base = root(node)
                    return asks(base) or (isinstance(base, ast.Name) and base.id in answers)
                for node in ast.walk(function):
                    if isinstance(node, ast.Subscript) and answered(node.value) and isinstance(node.slice, ast.Constant) \
                            and isinstance(node.slice.value, str):
                        found.append(f"{name}: {function.name} reads a field of GitHub's object")
                    if isinstance(node, ast.Attribute) and answered(node.value) \
                            and node.attr in ("get", "keys", "values", "items"):
                        found.append(f"{name}: {function.name} reads GitHub's object by {node.attr}")
                if function.name == "api_get":
                    for node in ast.walk(function):
                        if isinstance(node, ast.Return) and isinstance(node.value, ast.Name) \
                                and node.value.id == "data":
                            found.append("check.py: api_get hands GitHub's object to its caller")
        self.assertEqual(found, [])


# A stand-in secret whose characters stand nowhere else in a fresh process, held here as numbers only, each above
# U+00FF (the interpreter keeps every text of one character up to there for ever). Taken as it is: a named group of
# two syllables, a third, and a range of syllables.
RARE = (0xC00D, 0xBDC1, 0xC27B, 0xD4DB, 0xB06D, 0xB06F)
WALK = r'''
import gc, json, os, sys, warnings
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import check
RARE = frozenset(json.loads(sys.argv[2]))
NAME = "COMMIT_CHECK_PRIVATE_PATTERN"


def holds(value):
    if isinstance(value, str):
        return not value.isascii() and any(ord(ch) in RARE for ch in value)
    if isinstance(value, (bytes, bytearray)):
        data = bytes(value)
        return not data.isascii() and any(ord(ch) in RARE for ch in data.decode("utf-8", "ignore"))
    return False


def alive():
    """Every holder of a text that holds one of the characters: each object is looked at itself, then what it holds
    (the keys of a dictionary too, which the collector does not visit), from every object the collector knows."""
    passed = {id(text) for text in getattr(check, "EVERY", ())}  # the one text of every code point
    found, seen, stack = [], set(), gc.get_objects() + [os.environ._data]
    while stack:
        thing = stack.pop()
        if id(thing) in seen or id(thing) in passed:
            continue
        seen.add(id(thing))
        if holds(thing):
            found.append(type(thing).__name__)
            continue
        if isinstance(thing, (str, bytes, bytearray)):
            continue
        try:
            inner = list(gc.get_referents(thing))
        except Exception:
            continue
        if isinstance(thing, dict):
            inner += list(thing.keys())
        for value in inner:
            if id(value) not in passed and holds(value):
                found.append(type(thing).__name__ + ("" if type(thing).__name__ != "frame" else " of " + thing.f_code.co_name))
        stack.extend(inner)
    return sorted(set(found))


def put(end):
    g, a, b, c, d, e = map(chr, json.loads(sys.argv[3]))
    os.environ[NAME] = "(?P<" + g + ">" + a + b + ")" + c + "[" + d + "-" + e + "]" + end
    os.environ["FORK_CHECK_PRIVATE_PATTERN"] = c + "-the other name"  # read by no call here, taken out all the same


def planted():
    return chr(json.loads(sys.argv[3])[1]) + "-control"


report = {"before": alive()}


class Thing:
    pass


def kept_frame():
    text = planted()
    try:
        raise ValueError("made")
    except ValueError as error:
        return error.__traceback__, len(text)


for control in ("key", "value", "tuple", "set", "attribute", "frame", "environment"):
    held = None
    if control == "key":
        held = {planted(): 1}
    elif control == "value":
        held = {"k": planted()}
    elif control == "tuple":
        held = (planted(),)
    elif control == "set":
        held = {planted()}
    elif control == "attribute":
        held = Thing()
        held.attribute = planted()
    elif control == "frame":
        held = kept_frame()
    else:
        os.environ["CONTROL_PLANTED"] = planted()
    report["control " + control] = alive()
    held = None
    os.environ.pop("CONTROL_PLANTED", None)
report["after the controls"] = alive()


def trouble_in_the_compiler(*args, **kwargs):
    raise ValueError("made")


real_parse = check.parser.parse


def warning_in_the_parser(*args, **kwargs):
    warnings.warn("made", FutureWarning)
    return real_parse(*args, **kwargs)


for way, end in (("taken", ""), ("not a pattern", "("), ("refused by the form", "."),
                 ("refused by the sweep", chr(0x3B9)), ("an error inside the compiler", ""),
                 ("a warning inside the parser", "")):
    real_compile = check.re._compiler.compile
    if way == "an error inside the compiler":
        check.re._compiler.compile = trouble_in_the_compiler
    if way == "a warning inside the parser":
        check.parser.parse = warning_in_the_parser
    put(end)
    try:
        kept = check.judge_secret(NAME)
        outcome = "a compiled pattern"
    except check.Problem as problem:
        kept = problem
        outcome = str(problem)
    check.re._compiler.compile, check.parser.parse = real_compile, real_parse
    report[way] = [outcome[:40]] + alive()
    kept = None
    os.environ.pop(NAME, None)
    os.environ.pop("FORK_CHECK_PRIVATE_PATTERN", None)
    check.ACCEPTED.clear()
held = "".join(map(chr, range(0x110000)))  # equal to the one text of every code point, and another text
report["control an equal copy of the one text of every code point"] = alive()
held = None
print(json.dumps(report))
'''


class AliveTest(unittest.TestCase):
    """After the secret's function has returned or raised, nothing alive in the process holds the secret's text or a
    character of it, and no process the check starts is given it."""

    def test_after_the_function_nothing_alive_holds_a_character_of_the_secret(self):
        done = subprocess.run([sys.executable, "-I", "-c", WALK, str(HERE), json.dumps(sorted(RARE)), json.dumps(RARE)],
                              capture_output=True, text=True, env=clean_env(), timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        report = json.loads(done.stdout)
        self.assertEqual(report["before"], [])
        for control in ("key", "value", "tuple", "set", "attribute", "frame", "environment",
                        "an equal copy of the one text of every code point"):
            with self.subTest(control=control):
                self.assertNotEqual(report["control " + control], [])  # the walk finds what is planted
        self.assertIn("frame of kept_frame", report["control frame"])
        self.assertEqual(report["after the controls"], [])
        fixed = "the private pattern given in the secret is"
        for way, outcome in (("taken", "a compiled pattern"), ("not a pattern", fixed), ("refused by the form", fixed),
                             ("refused by the sweep", fixed), ("an error inside the compiler", fixed),
                             ("a warning inside the parser", fixed)):
            with self.subTest(way=way):
                self.assertEqual(report[way], [outcome[:40]])

    def test_no_process_the_check_starts_is_given_the_secret(self):
        import shutil
        real = shutil.which("git")
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        names = folder / "names.txt"
        stand_in = folder / "git"
        stand_in.write_text(f"#!{sys.executable}\nimport os, sys\nwith open({str(names)!r}, 'a') as handle:\n"
                            f"    handle.write(''.join(name + chr(10) for name in os.environ))\n"
                            f"os.execv({real!r}, [{real!r}] + sys.argv[1:])\n")
        stand_in.chmod(0o755)
        repo = Repo(folder / "repo")
        base = repo.commit("The base commit")
        repo.commit("A change")
        settings = folder / "settings.json"
        settings.write_text(json.dumps({"exempt_through": base, "private_pattern_expected": True, "fork_way_open": False,
                                        "outside_runs_held_since": None}))
        env = {**clean_env(), "PATH": f"{folder}{os.pathsep}{os.environ.get('PATH', '')}",
               "COMMIT_CHECK_PRIVATE_PATTERN": "zorb" "latt", "FORK_CHECK_PRIVATE_PATTERN": "quix" "otl"}
        done = subprocess.run([sys.executable, "-I", str(CHECK), "--repo", str(repo.root), "--from", base, "--head", "HEAD",
                               "--settings", str(settings), "--context", "own", "--compare-settings", base,
                               "--verified-shas", os.devnull], capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        seen = set(names.read_text().split())
        self.assertIn("PATH", seen)  # the stand-in was asked
        self.assertEqual(sorted(seen & {"COMMIT_CHECK_PRIVATE_PATTERN", "FORK_CHECK_PRIVATE_PATTERN"}), [])

    def test_git_s_environment_leaves_out_the_secrets_whoever_calls_it(self):
        check = load("check.py")
        names = ("COMMIT_CHECK_PRIVATE_PATTERN", "FORK_CHECK_PRIVATE_PATTERN", "COMMIT_CHECK_ANOTHER", "FORK_CHECK_X")
        saved = {name: os.environ.get(name) for name in names}
        os.environ.update({name: "zorb" "latt" for name in names})
        try:
            given = check.git_env()
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
        self.assertEqual(sorted(set(given) & set(names)), [])
        self.assertIn("PATH", given)

    def test_every_reader_of_the_environment_reads_a_name_of_its_own(self):
        import ast
        found = []
        for name in ("check.py", "fork_paths.py"):
            tree = ast.parse((HERE / name).read_text())
            parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
            readers = [node for node in ast.walk(tree) if isinstance(node, ast.Attribute) and node.attr == "environ"]
            inside = set()
            for function in (node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)):
                for node in ast.walk(function):
                    if not (isinstance(node, ast.Attribute) and node.attr == "environ"):
                        continue
                    inside.add(node)
                    use = parents.get(node)
                    call = parents.get(use)
                    by_name = isinstance(use, ast.Attribute) and use.attr == "get" and isinstance(call, ast.Call) \
                        and call.args and isinstance(call.args[0], ast.Constant) \
                        and not call.args[0].value.startswith(("COMMIT_CHECK_", "FORK_CHECK_"))
                    if not by_name and function.name not in ("judge_secret", "git_env"):
                        found.append(f"{name}: {function.name}")
            found += [f"{name}: outside every function" for node in readers if node not in inside]
        self.assertEqual(found, [])

    def test_the_check_imports_nothing_whose_buffers_a_walk_cannot_see(self):
        import ast
        for name in ("check.py", "fork_paths.py"):
            tree = ast.parse((HERE / name).read_text())
            imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                        for alias in node.names}
            imported |= {node.module.split(".")[0] for node in ast.walk(tree)
                         if isinstance(node, ast.ImportFrom) and node.module}
            with self.subTest(name=name):
                self.assertEqual(sorted(imported & {"io", "ctypes", "array", "mmap"}), [])


class RunTestsTest(unittest.TestCase):
    """The runner of these tests fails when a test fails and when it cannot find or run every test it found."""

    def run_in(self, files):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        for name, text in files.items():
            (folder / name).write_text(text)
        done = subprocess.run([sys.executable, "-I", str(HERE / "run_tests.py"), str(folder)], capture_output=True,
                              text=True, env=clean_env(), timeout=120)
        return done.returncode, done.stdout + done.stderr

    def test_passing_tests_pass_and_are_counted(self):
        code, out = self.run_in({"test_a.py": "import unittest\nclass A(unittest.TestCase):\n"
                                              "    def test_one(self): pass\n    def test_two(self): pass\n"})
        self.assertEqual(code, 0, out)
        self.assertIn("2 tests of the commit check passed", out)

    def test_what_each_share_prints_reaches_the_runner_s_output(self):
        code, out = self.run_in({"test_a.py": "import unittest\nclass A(unittest.TestCase):\n"
                                              "    def test_one(self): print('printed by a test')\n"})
        self.assertEqual(code, 0, out)
        self.assertIn("printed by a test", out)

    def test_a_failing_test_fails_the_run(self):
        code, out = self.run_in({"test_a.py": "import unittest\nclass A(unittest.TestCase):\n"
                                              "    def test_one(self): self.fail('made up')\n"})
        self.assertEqual(code, 1, out)

    def test_no_test_at_all_fails_the_run(self):
        code, out = self.run_in({"notes.txt": "nothing"})
        self.assertEqual(code, 1, out)
        self.assertIn("could not be found", out)

    def test_a_test_file_that_does_not_load_fails_the_run(self):
        code, out = self.run_in({"test_a.py": "import nothing_of_that_name\n"})
        self.assertEqual(code, 1, out)


if __name__ == "__main__":
    unittest.main()

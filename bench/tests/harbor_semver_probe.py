"""Runs what the pilot's Harbor runs of semver, in the Harbor install under test, and prints the results.

Run it with the Python of the Harbor install under test, never with the test suite's own, from an empty folder:

    <harbor venv>/bin/python -I harbor_semver_probe.py

Harbor's own code uses semver in one module, harbor.job_diff: it parses the versions of a task in two job locks with
semver.Version.parse and, from their major, minor and patch numbers, decides whether an earlier trial is reused,
regraded or run again, and with which reason; a version it cannot parse is refused with its own message. The probe
calls those functions of the installed Harbor and prints as JSON what came of them, with the version of semver.
"""
import json
from importlib.metadata import version

import semver
from harbor import job_diff

SOURCE = "1.2.3"
TARGETS = ["1.2.3", "2.0.0", "1.3.0", "1.2.4", "1.2.3-rc.1", "1.2.3+build.5"]

out = {"semver": version("semver"), "harbor_compares_with_this_semver": job_diff.semver is semver}
out["decisions"] = {}
for target in TARGETS:
    action = job_diff._version_action(SOURCE, target)
    out["decisions"][target] = [str(action), job_diff._version_reason(action, SOURCE, target)]
parsed = job_diff._parse_version("10.20.30-rc.1+build.5", source="target lock")
out["parsed"] = [parsed.major, parsed.minor, parsed.patch, parsed.prerelease, parsed.build]
out["refused"] = {}
for text in ["1.2", "01.2.3", "1.2.3.4", "v1.2.3"]:
    try:
        job_diff._parse_version(text, source="target lock")
        out["refused"][text] = None
    except ValueError as exc:
        out["refused"][text] = str(exc)
print(json.dumps(out))

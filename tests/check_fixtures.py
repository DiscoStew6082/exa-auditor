"""Assert linter output matches every "// expect:" marker in fixtures/ exactly:
same files, same lines, same order, same rule IDs, same fix text, clean exit."""

import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FINDING = re.compile(r"^(?P<path>.+?):(?P<line>\d+): \[(?P<rule>[\w-]+)\] (?P<fix>.*)$")
MARKER = re.compile(r"// expect: ([\w-]+)\s*$")

lint = subprocess.run(
    [sys.executable, "-B", "-m", "exa_auditor", "lint", str(ROOT / "fixtures")],
    capture_output=True,
    text=True,
    cwd=ROOT,
)

failures = []
if lint.returncode != 0:
    failures.append(f"linter exited {lint.returncode}, expected 0")
if lint.stderr.strip():
    failures.append(f"unexpected linter stderr: {lint.stderr.strip()[:300]}")

rules = {
    rule["id"]: rule["fix"]
    for rule in yaml.safe_load((ROOT / "rules" / "deprecations.yaml").read_text(encoding="utf-8"))["rules"]
}

actual = []
for line in lint.stdout.splitlines():
    if match := FINDING.match(line):
        actual.append((Path(match["path"]).name, int(match["line"]), match["rule"], match["fix"]))
    else:
        failures.append(f"unparseable linter output line: {line}")

expected = []
for fixture in sorted((ROOT / "fixtures").iterdir()):
    for number, line in enumerate(fixture.read_text(encoding="utf-8").splitlines(), 1):
        if match := MARKER.search(line):
            rule = match.group(1)
            expected.append((fixture.name, number, rule, rules[rule]))

if len(actual) != len(expected):
    failures.append(f"count mismatch: {len(actual)} findings vs {len(expected)} markers")
for index, (want, got) in enumerate(zip(expected, actual)):
    if want != got:
        failures.append(
            f"finding {index + 1}: expected {want[0]}:{want[1]} [{want[2]}] {want[3]!r}, "
            f"got {got[0]}:{got[1]} [{got[2]}] {got[3]!r}"
        )

if failures:
    print("\n".join(failures))
    sys.exit(1)
print(f"OK: {len(actual)}/{len(expected)} findings match files, lines, order, rules, and fix text; exit 0")
"""Assert linter output matches every "// expect:" marker in fixtures/, in order."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

result = subprocess.run(
    [sys.executable, "-B", "-m", "exa_auditor", "lint", str(ROOT / "fixtures")],
    capture_output=True,
    text=True,
    cwd=ROOT,
)
found = [
    match.group(1)
    for line in result.stdout.splitlines()
    if (match := re.search(r"\[([\w-]+)\]", line))
]

expected = []
for fixture in sorted((ROOT / "fixtures").iterdir()):
    for number, line in enumerate(fixture.read_text(encoding="utf-8").splitlines(), 1):
        if match := re.search(r"// expect: ([\w-]+)", line):
            expected.append((fixture.name, number, match.group(1)))

failures = []
if len(found) != len(expected):
    failures.append(f"count mismatch: {len(found)} findings vs {len(expected)} markers")
for (name, number, rule), got in zip(expected, found):
    if got != rule:
        failures.append(f"{name}:{number} expected [{rule}] got [{got}]")

if failures:
    print("\n".join(failures))
    sys.exit(1)
print(f"OK: {len(found)}/{len(expected)} findings match markers in order")
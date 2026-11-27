import re
from pathlib import Path

import yaml


RULE_FILE = Path(__file__).resolve().parents[1] / "rules" / "deprecations.yaml"
EXTENSIONS = {".py", ".js", ".ts"}
SKIP_DIRS = {"node_modules", "dist", "vendor", "build"}
QUOTED_KEY = re.compile(r"""(["'])([A-Za-z_$][\w$]*)\1(?=\s*:)""")


def lint(directory):
    rules = yaml.safe_load(RULE_FILE.read_text(encoding="utf-8"))["rules"]
    compiled = []
    for rule in rules:
        pattern = rule["match"]
        if rule["kind"] != "param-value":
            # Most rules list literal API names/paths, optionally separated by |.
            pattern = "|".join(re.escape(part) for part in pattern.split("|"))
        left_boundary = "" if rule["kind"] == "endpoint" else r"(?<![\w$])"
        compiled.append((rule, re.compile(left_boundary + r"(?:" + pattern + r")(?![\w$])")))

    for path in sorted(directory.rglob("*")):
        if path.suffix not in EXTENSIONS or not path.is_file():
            continue
        if SKIP_DIRS.intersection(path.relative_to(directory).parts):
            continue
        with path.open(encoding="utf-8", errors="replace") as source:
            for number, line in enumerate(source, 1):
                unquoted_keys = QUOTED_KEY.sub(r"\2", line)
                for rule, pattern in compiled:
                    candidate = unquoted_keys if rule["kind"] == "param-value" else line
                    if pattern.search(candidate):
                        print(f"{path}:{number}: [{rule['id']}] {rule['fix']}")
    return 0

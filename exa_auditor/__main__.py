import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(prog="python3 -m exa_auditor")
    commands = parser.add_subparsers(dest="command", required=True)
    lint_parser = commands.add_parser("lint", help="report deprecated Exa usage")
    lint_parser.add_argument("directory", type=Path)
    commands.add_parser("harness", help="make six billable/validation API calls")
    args = parser.parse_args()
    if args.command == "lint":
        if not args.directory.is_dir():
            lint_parser.error("directory must exist")
        from .lint import lint
        return lint(args.directory)
    from .harness import harness
    return harness()


if __name__ == "__main__":
    raise SystemExit(main())

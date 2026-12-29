"""Prints a saved evaluation report: python scripts/show_evaluation.py <file> [--wrong]"""

import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")


def show(name: str, value, depth: int, wrong: bool) -> None:
    space = "  " * depth
    if isinstance(value, dict) and "of" in value:
        print(f"{space}{name.replace('_', ' ')}: {value['passed']} of {value['of']}")
        for case in value["wrong"] if wrong else []:
            print(f"{space}  - {case}")
    elif isinstance(value, list):
        print(f"{space}{name.replace('_', ' ')}: {len(value)}, to read in the file")
    elif isinstance(value, dict):
        print(f"{space}{name.replace('_', ' ')}")
        for key, inner in value.items():
            show(key, inner, depth + 1, wrong)
    else:
        print(f"{space}{name.replace('_', ' ')}: {value}")


if __name__ == "__main__":
    for chosen, report in json.loads(Path(sys.argv[1]).read_text("utf-8")).items():
        show(chosen, report, 0, "--wrong" in sys.argv)

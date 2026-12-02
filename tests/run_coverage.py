import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MINIMUM = 80


def main():
    with tempfile.TemporaryDirectory() as folder:
        data, report = f"--data-file={folder}/data", Path(folder) / "coverage.json"

        def coverage(command, *args):
            return subprocess.run([sys.executable, "-m", "coverage", command, data, *args], cwd=ROOT).returncode

        failed = coverage("run", "--branch", "--source=stanner,web,scripts", "-m", "unittest", "discover", "tests")
        coverage("report", "--show-missing")
        coverage("json", "-o", str(report), "--quiet")
        found = json.loads(report.read_text())

    totals = found["totals"]
    functions = [f for file in found["files"].values() for name, f in file["functions"].items()
                 if name and f["summary"]["num_statements"]]
    measured = {
        "lines": (totals["covered_lines"], totals["num_statements"]),
        "branches": (totals["covered_branches"], totals["num_branches"]),
        "functions": (sum(bool(f["executed_lines"]) for f in functions), len(functions)),
    }
    for name, (hit, total) in measured.items():
        percent = 100 * hit / total
        print(f"{name:<10}{percent:6.1f}%  ({hit}/{total})")
        failed |= percent < MINIMUM
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()

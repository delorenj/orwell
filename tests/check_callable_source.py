import argparse
import json
import os
from pathlib import Path
import subprocess

REPO = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description="Run secret-free source checks and retain exact command output")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    env = {"HOME": os.environ["TMPDIR"], "TMPDIR": os.environ["TMPDIR"], "PATH": os.environ["PATH"]}
    checks = [
        ["npm", "run", "typecheck"],
        ["npm", "run", "build"],
        ["/usr/bin/python3", "-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
        ["/usr/bin/python3", "-B", "tests/run_callable_local.py"],
        ["git", "diff", "--check"],
    ]
    results = []
    for index, command in enumerate(checks):
        result = subprocess.run(command, cwd=REPO, env=env, capture_output=True, text=True, timeout=60)
        (args.output / f"{index}.stdout.txt").write_text(result.stdout)
        (args.output / f"{index}.stderr.txt").write_text(result.stderr)
        results.append({"command": command, "exit_code": result.returncode})
        print(json.dumps(results[-1]))
    (args.output / "checks.json").write_text(json.dumps(results, indent=2) + "\n")
    if any(row["exit_code"] != 0 for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

"""Opt-in owned Docker rehearsal; existing pinned images only, no mounts/ports/egress."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import uuid

REPO = Path(__file__).resolve().parents[1]
N8N = "docker.n8n.io/n8nio/n8n@sha256:bd9665748be1ded236f2d5cf824b4abb3b462c03f56a88f79b7e96ddabcc5c38"
PYTHON = "python@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e"
FILES = ["03_clock_action.py", "04_clock_state.py", "clock_state.py", "browser_provider.py",
         "fixture_browser.py", "callable_server.py"]
TOKEN = "infr184_disposable_fixture_only_00000001"


def run(*args, timeout=30, check=True):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False,
                            env={"PATH": "/usr/bin:/bin", "HOME": os.environ["TMPDIR"],
                                 "TMPDIR": os.environ["TMPDIR"]})
    if check and result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {args[:3]}\n{result.stderr}\n{result.stdout}")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if os.environ.get("ORWELL_DOCKER_REHEARSAL") != "1":
        parser.error("Set ORWELL_DOCKER_REHEARSAL=1 explicitly")
    if not os.environ.get("TMPDIR") or not Path(os.environ["TMPDIR"]).is_dir():
        parser.error("Assigned private TMPDIR required")
    # Fresh private evidence outside every source checkout.
    output = args.output.absolute()
    shared_source = Path(run("git", "-C", str(REPO), "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()).parent
    if output.resolve() != output or output.exists() or output.is_relative_to(shared_source) or output.is_symlink():
        parser.error("Use a fresh canonical private output directory outside source")
    output.mkdir(mode=0o700, parents=True)
    ids = []
    receipt = {"scope": "fixture-only-not-native-browser-qualification", "images": {}, "containers": [], "cleanup": []}
    try:
        for image in (N8N, PYTHON):
            receipt["images"][image] = json.loads(run("docker", "image", "inspect", image).stdout)[0]["Id"]
        with tempfile.TemporaryDirectory(prefix="orwell-noegress-", dir=os.environ["TMPDIR"]) as temporary:
            stage = Path(temporary) / "fixture"
            stage.mkdir(mode=0o700)
            (stage / "scripts").mkdir()
            for name in FILES:
                shutil.copyfile(REPO / "scripts" / name, stage / "scripts" / name)
            # Tripwires: fixture mode must never import auth or camoufox, even though present.
            (stage / "scripts" / "auth.py").write_text('raise RuntimeError("AUTH IMPORT FORBIDDEN IN REHEARSAL")\n')
            (stage / "scripts" / "camoufox").mkdir()
            (stage / "scripts" / "camoufox" / "__init__.py").write_text('raise RuntimeError("REAL BROWSER IMPORT FORBIDDEN")\n')
            state = stage / "state"
            state.mkdir(mode=0o700)
            (state / "outputs").mkdir()
            (state / ".orwell-fixture").write_text("disposable-orwell-fixture-v1\n")
            (state / "clock.json").write_text('{"status":"clocked_out"}')
            pkg = stage / "package"
            (pkg / "dist/nodes/Orwell").mkdir(parents=True)
            shutil.copyfile(REPO / "package.json", pkg / "package.json")
            for name in ("Orwell.node.js", "CallableTransport.js", "Orwell.node.json", "orwell.svg"):
                shutil.copyfile(REPO / "dist/nodes/Orwell" / name, pkg / "dist/nodes/Orwell" / name)
            shutil.copyfile(REPO / "tests/callable_harness.cjs", stage / "harness.cjs")
            (stage / "tests").mkdir()
            shutil.copyfile(REPO / "tests/fixture_server.py", stage / "tests/fixture_server.py")
            receipt["staged_sha256"] = {str(p.relative_to(stage)): hashlib.sha256(p.read_bytes()).hexdigest()
                                         for p in sorted(stage.rglob("*")) if p.is_file()}
            common = ["--user", f"{os.getuid()}:{os.getgid()}", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
                      "--cpus", "1", "--memory", "512m", "--memory-swap", "512m", "--pids-limit", "64", "--restart", "no",
                      "--workdir", "/fixture", "--entrypoint", "/usr/bin/env"]
            suffix = uuid.uuid4().hex[:12]
            python_id = run("docker", "create", "--pull", "never", "--name", "infr184-orwell-python-" + suffix,
                            "--network", "none", *common, PYTHON,
                            "-i", "PATH=/usr/local/bin:/usr/bin:/bin", "HOME=/fixture/home", "TMPDIR=/fixture/state",
                            "ORWELL_CALL_TOKEN=" + TOKEN, "ORWELL_BOUNDARY_PORT=18085",
                            "/usr/local/bin/python", "-B", "/fixture/tests/fixture_server.py",
                            "--port", "18084", "--state-root", "/fixture/state", "--provider", "fixture").stdout.strip()
            ids.append(python_id)
            run("docker", "cp", "-a", str(stage) + "/.", python_id + ":/fixture")
            info = json.loads(run("docker", "inspect", python_id).stdout)[0]
            inspect_safe(info, "none")
            receipt["containers"].append(safe_info(info))
            run("docker", "start", python_id)
            # Bounded readiness read, not a recurring clock.
            logs = ""
            for _ in range(30):
                log_result = run("docker", "logs", python_id)
                logs = log_result.stdout + log_result.stderr
                if '"ready": true' in logs:
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError("Fixture server not ready: " + logs)
            n8n_id = run("docker", "create", "--pull", "never", "--name", "infr184-orwell-n8n-" + suffix,
                         "--network", "container:" + python_id, *common, N8N,
                         "-i", "PATH=/usr/local/bin:/usr/bin:/bin", "HOME=/fixture/home", "TMPDIR=/fixture/state",
                         "NODE_PATH=/usr/local/lib/node_modules/n8n/node_modules", "ORWELL_CALL_PORT=18084",
                         "ORWELL_CALL_TOKEN=" + TOKEN, "ORWELL_BOUNDARY_PORT=18085", "node", "/fixture/harness.cjs", "/fixture/state", "/fixture/package").stdout.strip()
            ids.append(n8n_id)
            run("docker", "cp", "-a", str(stage) + "/.", n8n_id + ":/fixture")
            info = json.loads(run("docker", "inspect", n8n_id).stdout)[0]
            inspect_safe(info, "container:" + python_id)
            receipt["containers"].append(safe_info(info))
            result = run("docker", "start", "--attach", n8n_id, timeout=45, check=False)
            (output / "n8n.stdout.txt").write_text(result.stdout)
            (output / "n8n.stderr.txt").write_text(result.stderr)
            exit_code = json.loads(run("docker", "inspect", n8n_id).stdout)[0]["State"]["ExitCode"]
            receipt["n8n_exit_code"] = exit_code
            if exit_code or result.returncode:
                raise RuntimeError(f"n8n harness failed: {result.stderr}\n{result.stdout}")
            logs = run("docker", "logs", python_id, check=False)
            (output / "python.stdout.txt").write_text(logs.stdout)
            (output / "python.stderr.txt").write_text(logs.stderr)
            proof_line = next(line for line in result.stdout.splitlines() if line.startswith("ORWELL_PROOF="))
            receipt["proof"] = json.loads(proof_line.split("=", 1)[1])
            run("docker", "cp", python_id + ":/fixture/state/events.jsonl", str(output / "provider-events.jsonl"))
            receipt["status"] = "PASS"
    except Exception as error:
        receipt["status"] = "FAIL"
        receipt["error"] = str(error)
        raise
    finally:
        for cid in reversed(ids):
            result = run("docker", "rm", "-f", cid, check=False)
            absent = run("docker", "inspect", cid, check=False).returncode != 0
            receipt["cleanup"].append({"id": cid, "remove_exit": result.returncode, "absent": absent})
        (output / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
        print(json.dumps({"status": receipt.get("status"), "receipt": str(output / "receipt.json")}))


def inspect_safe(info, network):
    host = info["HostConfig"]
    assert host["NetworkMode"] == network
    assert not info["Mounts"] and not host.get("Binds") and not host.get("PortBindings")
    assert not host.get("PublishAllPorts")
    assert host["CapDrop"] == ["ALL"] and "no-new-privileges:true" in host["SecurityOpt"]
    assert host["Memory"] == 512 * 1024 * 1024 and host["NanoCpus"] == 1000000000
    assert host["PidsLimit"] == 64 and host["RestartPolicy"]["Name"] == "no"
    assert info["Config"]["User"] == f"{os.getuid()}:{os.getgid()}"


def safe_info(info):
    return {"id": info["Id"], "image": info["Image"], "user": info["Config"]["User"],
            "mounts": info["Mounts"], "network": info["HostConfig"]["NetworkMode"],
            "host_config": {key: info["HostConfig"][key] for key in (
                "PortBindings", "CapDrop", "SecurityOpt", "NanoCpus", "Memory", "MemorySwap", "PidsLimit", "RestartPolicy")},
            "environment": info["Config"]["Env"], "command": info["Config"]["Cmd"]}


if __name__ == "__main__":
    main()

"""Check startup of the frozen CLI and GUI with an isolated home and fake tools."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from stubs import write_stubs


def main():
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "dist/distrohopper").resolve()
    with tempfile.TemporaryDirectory(prefix="distrohopper-bundle-test-") as name:
        root = Path(name)
        stubs = write_stubs(root / "stubs")
        env = dict(os.environ)
        env.update(
            HOME=str(root / "home"),
            XDG_CONFIG_HOME=str(root / "config"),
            XDG_DATA_HOME=str(root / "data"),
            XDG_STATE_HOME=str(root / "state"),
            XDG_CACHE_HOME=str(root / "cache"),
            QT_QPA_PLATFORM="offscreen",
            PATH=f"{stubs}:/usr/bin:/bin",
        )
        for args in (["--version"], ["--help"]):
            result = subprocess.run([str(binary), *args], env=env, capture_output=True, text=True, timeout=20)
            if result.returncode:
                raise RuntimeError(result.stderr)
        # The system tools started by the executable must load the system's libraries, not the bundled ones.
        tools_env = {**env, "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        result = subprocess.run(
            [str(binary), "--check-tools"], env=tools_env, capture_output=True, text=True, timeout=120
        )
        if result.returncode:
            raise RuntimeError("system tools do not start from the executable:\n" + result.stdout + result.stderr)
        # Boot the helper as the current user, using its fake root. An unknown
        # operation must be rejected before any administrative action is run.
        helper_env = {**env, "DISTROHOPPER_TEST_ROOT": str(root / "fake-root")}
        result = subprocess.run(
            [str(binary), "--privileged-helper"],
            env=helper_env,
            text=True,
            input=json.dumps({"id": 1, "op": "unknown-for-validation", "args": {}}) + "\n",
            capture_output=True,
            timeout=20,
        )
        messages = [json.loads(line) for line in result.stdout.splitlines()]
        if (
            result.returncode
            or not messages[0].get("ready")
            or "unknown operation" not in messages[-1].get("error", "")
        ):
            raise RuntimeError(result.stderr or result.stdout)
        proc = subprocess.Popen(
            [str(binary), "gui"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            time.sleep(4)
            if proc.poll() is not None:
                out, err = proc.communicate()
                raise RuntimeError(err or out or f"GUI exited with {proc.returncode}")
        finally:
            # AppImage extraction adds a launcher that does not forward SIGTERM.
            # Stop the whole isolated process group, including the frozen GUI.
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            out, err = proc.communicate(timeout=10)
        if "Traceback" in err:
            raise RuntimeError(err)
    print("Portable CLI, test helper and offscreen GUI start successfully.")
    print("GUI termination is forced by this startup check; graceful closing is covered by the source GUI tests.")


if __name__ == "__main__":
    main()

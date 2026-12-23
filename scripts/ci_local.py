"""Run the Python CI job locally in a fresh virtual environment.

    python scripts/ci_local.py

Mirrors .github/workflows/ci.yml (python job): install pinned requirements,
install the backend, check the frozen task hash, run offline tests, run the
fake-client pipeline check. Needs network access for pip only.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(cmd: list[str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pica-ci-") as tmp:
        env_dir = Path(tmp) / "venv"
        venv.EnvBuilder(with_pip=True).create(env_dir)
        bindir = env_dir / ("Scripts" if sys.platform == "win32" else "bin")
        py = str(bindir / ("python.exe" if sys.platform == "win32" else "python"))
        try:
            run([py, "-m", "pip", "install", "-r", "requirements.txt"])
            run([py, "-m", "pip", "install", "-e", "backend", "--no-deps"])
            run([py, "-m", "pica.eval.freeze", "--check"])
            run([py, "-m", "pytest", "-m", "not live"])
            run([py, "-m", "pica.eval.run", "--fake", "--runs", "2"])
        except subprocess.CalledProcessError as exc:
            print(f"CI check failed: {exc}", file=sys.stderr)
            return 1
    print("local CI passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

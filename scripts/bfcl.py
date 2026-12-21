"""Download and inspect BFCL JSONL files (Apache-2.0, Berkeley Function Calling Leaderboard).

Standalone, standard library only. Run it with the isolated interpreter flag so nothing in the
downloaded directory can shadow a module:

    python -I scripts/bfcl.py download <empty-dir> [--base-url URL]
    python -I scripts/bfcl.py inspect <dir>

The files are never committed. The upstream path below is unconfirmed: check it against the
BFCL repository before relying on it, and pass --base-url if it moved.
"""

import json
import sys
import urllib.request
from pathlib import Path

DEFAULT_BASE = "https://raw.githubusercontent.com/ShishirPatil/gorilla/main/berkeley-function-call-leaderboard/bfcl_eval/data"
FILES = ["BFCL_v3_simple.json", "BFCL_v3_multiple.json", "BFCL_v3_multi_turn_base.json"]


def download(dest: Path, base: str) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    if any(dest.iterdir()):
        raise SystemExit(f"{dest} is not empty: download into a fresh directory")
    if not base.startswith("https://"):
        raise SystemExit("--base-url must be https")
    for name in FILES:
        with urllib.request.urlopen(f"{base}/{name}", timeout=60) as resp:  # noqa: S310 - https enforced above
            (dest / name).write_bytes(resp.read())
        print("saved", name)


def inspect(directory: Path) -> None:
    for path in sorted(directory.glob("*.json")):
        fields, good, bad = set(), 0, 0
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    bad += 1
                    continue
                good += 1
                if isinstance(obj, dict) and len(fields) < 40:
                    fields |= set(obj)
        print(f"{path.name}: {good} lines ok, {bad} malformed, fields: {sorted(fields)}")


def main(argv: list[str]) -> None:
    if len(argv) < 2 or argv[0] not in ("download", "inspect"):
        raise SystemExit(__doc__)
    target = Path(argv[1])
    if argv[0] == "download":
        base = argv[argv.index("--base-url") + 1] if "--base-url" in argv else DEFAULT_BASE
        download(target, base)
    else:
        inspect(target)


if __name__ == "__main__":
    main(sys.argv[1:])

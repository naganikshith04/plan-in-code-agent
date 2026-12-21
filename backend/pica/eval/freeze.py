"""Write or check tasks/FROZEN.sha256.

    python -m pica.eval.freeze          # write the hash (do this once, before the first real run)
    python -m pica.eval.freeze --check  # exit 1 if the file differs from the frozen hash
"""

from __future__ import annotations

import sys

from .tasks import HASH_PATH, TASKS_PATH, TaskHashError, compute_hash, verify_frozen


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--check" in argv:
        if not HASH_PATH.exists():
            print("tasks are not frozen yet (tasks/FROZEN.sha256 absent); run `python -m pica.eval.freeze`")
            return 0
        try:
            print("task hash ok:", verify_frozen())
        except TaskHashError as exc:
            print("FAIL:", exc)
            return 1
        return 0
    digest = compute_hash(TASKS_PATH)
    HASH_PATH.write_text(f"{digest}  tasks.jsonl\n", encoding="utf-8")
    print("froze", TASKS_PATH.name, digest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

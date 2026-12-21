"""Per-run sandbox: a temp directory plus an in-memory key-value store."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path


class ToolError(Exception):
    """A tool refused or failed. Message is safe to show to the model."""


class SandboxError(ToolError):
    pass


MAX_FILES = 50
MAX_READ_BYTES = 1_000_000


class Sandbox:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    def resolve(self, rel: str) -> Path:
        if not isinstance(rel, str) or not rel.strip():
            raise SandboxError("path must be a non-empty string")
        if "\x00" in rel:
            raise SandboxError("path contains a NUL byte")
        norm = rel.strip().replace("\\", "/")
        if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm) or ":" in norm:
            raise SandboxError("absolute, drive-letter and UNC paths are not allowed")
        parts = [p for p in norm.split("/") if p not in ("", ".")]
        if not parts:
            raise SandboxError("path must name a file")
        if ".." in parts:
            raise SandboxError("'..' is not allowed in paths")
        current = self.root
        for part in parts:
            current = current / part
            if current.is_symlink():
                raise SandboxError("symlinks are not allowed")
        if not current.resolve().is_relative_to(self.root):
            raise SandboxError("path escapes the sandbox")
        return current

    def read(self, rel: str) -> str:
        path = self.resolve(rel)
        if not path.is_file():
            raise ToolError(f"file not found: {rel}")
        if path.stat().st_size > MAX_READ_BYTES:
            raise ToolError("file is too large to read")
        return path.read_text(encoding="utf-8", errors="replace")

    def write(self, rel: str, content: str) -> str | None:
        path = self.resolve(rel)
        old = path.read_text(encoding="utf-8") if path.is_file() else None
        if old is None and len(self.list()) >= MAX_FILES:
            raise ToolError("sandbox file limit reached")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="")
        return old

    def list(self) -> list[str]:
        out = []
        for p in sorted(self.root.rglob("*")):
            if p.is_file() and not p.is_symlink():
                out.append(p.relative_to(self.root).as_posix())
        return out[:200]


class ToolContext:
    """Everything a tool handler may touch for one run."""

    def __init__(self, seed: dict | None = None):
        self._tmp = tempfile.TemporaryDirectory(prefix="pica-")
        self.sandbox = Sandbox(Path(self._tmp.name))
        self.kv: dict = {}
        seed = seed or {}
        for rel, content in seed.get("files", {}).items():
            self.sandbox.write(rel, content)
        for key, value in seed.get("kv", {}).items():
            self.kv[key] = str(value)

    def snapshot(self) -> dict:
        return {
            "files": {rel: self.sandbox.read(rel) for rel in self.sandbox.list()},
            "kv": dict(self.kv),
        }

    def close(self) -> None:
        self._tmp.cleanup()

    def __enter__(self) -> "ToolContext":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

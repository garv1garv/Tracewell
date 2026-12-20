"""Content-addressed cassette storage with atomic writes."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from tracewell.cassette.models import (
    FORMAT_VERSION,
    Manifest,
    Step,
    UnsupportedFormatVersionError,
)


def atomic_write_bytes(target: Path, data: bytes) -> None:
    """Atomically write bytes to target using a temp file and os.replace."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".tmp_", suffix=".part")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_text(target: Path, text: str) -> None:
    """Atomically write UTF-8 text to target."""
    atomic_write_bytes(target, text.encode("utf-8"))


class CassetteStore:
    """Manages reading and writing runs in .tracewell/runs/<run_id>/."""

    def __init__(self, base_dir: Path | str = ".tracewell") -> None:
        """Initialize store rooted at base_dir."""
        self.base_dir = Path(base_dir)
        self.runs_dir = self.base_dir / "runs"

    def run_dir(self, run_id: str) -> Path:
        """Return the directory path for a given run_id."""
        return self.runs_dir / run_id

    def init_run(self, manifest: Manifest) -> Path:
        """Create run directory and write initial manifest atomically."""
        rdir = self.run_dir(manifest.run_id)
        (rdir / "blobs").mkdir(parents=True, exist_ok=True)
        atomic_write_text(rdir / "manifest.json", manifest.model_dump_json(indent=2))
        return rdir

    def write_manifest(self, manifest: Manifest) -> None:
        """Atomically update manifest.json for a run."""
        rdir = self.run_dir(manifest.run_id)
        atomic_write_text(rdir / "manifest.json", manifest.model_dump_json(indent=2))

    def put_blob(self, run_id: str, data: bytes) -> str:
        """Store bytes once by SHA-256 hash and return the hex digest."""
        digest = hashlib.sha256(data).hexdigest()
        blob_path = self.run_dir(run_id) / "blobs" / digest
        if not blob_path.exists():
            atomic_write_bytes(blob_path, data)
        return digest

    def put_json_blob(self, run_id: str, obj: Any) -> str:
        """Serialize obj as UTF-8 JSON and store as a content-addressed blob."""
        raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return self.put_blob(run_id, raw)

    def get_blob(self, run_id: str, digest: str) -> bytes:
        """Read raw bytes for a blob digest."""
        blob_path = self.run_dir(run_id) / "blobs" / digest
        if not blob_path.is_file():
            raise FileNotFoundError(
                f"Blob '{digest}' not found in run '{run_id}'. "
                "The cassette may be corrupted or incomplete."
            )
        return blob_path.read_bytes()

    def get_json_blob(self, run_id: str, digest: str) -> Any:
        """Read and parse a JSON blob."""
        return json.loads(self.get_blob(run_id, digest).decode("utf-8"))

    def append_step(self, run_id: str, step: Step) -> None:
        """Append a single Step line to steps.jsonl."""
        steps_path = self.run_dir(run_id) / "steps.jsonl"
        steps_path.parent.mkdir(parents=True, exist_ok=True)
        line = step.model_dump_json() + "\n"
        with steps_path.open("a", encoding="utf-8") as f:
            f.write(line)
            f.flush()

    def load_manifest(self, run_id: str) -> Manifest:
        """Load and validate manifest.json, rejecting unknown format_version."""
        manifest_path = self.run_dir(run_id) / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(
                f"Run '{run_id}' not found at {manifest_path}. "
                "Run 'tracewell ls' to see available runs."
            )
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        version = raw.get("format_version")
        if version != FORMAT_VERSION:
            raise UnsupportedFormatVersionError(
                f"Unsupported cassette format_version={version!r} in '{manifest_path}'. "
                f"This version of Tracewell supports format_version={FORMAT_VERSION}. "
                "Upgrade Tracewell or re-record the cassette."
            )
        return Manifest.model_validate(raw)

    def load_steps(self, run_id: str) -> list[Step]:
        """Load all steps from steps.jsonl in order."""
        steps_path = self.run_dir(run_id) / "steps.jsonl"
        if not steps_path.is_file():
            return []
        steps: list[Step] = []
        for line in steps_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped:
                steps.append(Step.model_validate_json(stripped))
        return steps

    def list_runs(self) -> list[Manifest]:
        """List all valid runs sorted by started_at descending."""
        if not self.runs_dir.is_dir():
            return []
        manifests: list[Manifest] = []
        for entry in self.runs_dir.iterdir():
            if entry.is_dir() and (entry / "manifest.json").is_file():
                try:
                    manifests.append(self.load_manifest(entry.name))
                except (UnsupportedFormatVersionError, ValueError):
                    continue
        manifests.sort(key=lambda m: m.started_at, reverse=True)
        return manifests

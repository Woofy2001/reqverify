"""Canonical RunManifest Pydantic v2 contract and provenance helpers (Guide §6.4, NFR-06)."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, Field, model_validator

from reqverify.schemas.reports import ReportManifest

_SECRET_PATTERN = re.compile(r"sk-ant-[A-Za-z0-9\-_]+")


class RunManifest(BaseModel):
    """Immutable audit record capturing complete provenance for an experimental run."""

    run_id: str
    model: str = "claude-sonnet-5-5"
    effort: str = "medium"
    app_url: str = "http://localhost:3000"
    requirements_path: str = ""
    sdk_versions: Dict[str, str] = Field(default_factory=dict)
    playwright_browser_build: str = "chromium-1248"
    reqverify_commit: str = "unknown"
    sut_commit: str = "clean"
    mutant_id: str = "clean"
    document_sha256: str = "unknown"
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_tokens: int = 0
    cost_estimate_usd: float = 0.0
    total_duration_s: float = 0.0
    cache_hit_ratio: float = 0.0
    response_ids: List[str] = Field(default_factory=list)
    timestamp_iso: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    @model_validator(mode="after")
    def _sync_total_tokens(self) -> RunManifest:
        computed = self.total_input_tokens + self.total_output_tokens
        if self.total_tokens == 0 and computed > 0:
            self.total_tokens = computed
        return self


def get_installed_package_versions() -> Dict[str, str]:
    """Inspect and return current environment versions of key dependencies."""
    packages = ["anthropic", "langgraph", "langgraph-checkpoint-sqlite", "playwright", "pydantic", "scipy", "pytest", "click"]
    versions: Dict[str, str] = {}
    for pkg in packages:
        try:
            versions[pkg] = version(pkg)
        except PackageNotFoundError:
            versions[pkg] = "not-installed"
    return versions


def get_playwright_browser_build() -> str:
    """Return installed Playwright Chromium build identifier without launching a browser."""
    try:
        import playwright

        pkg_root = Path(playwright.__file__).resolve().parent
        browsers_json = pkg_root / "driver" / "package" / "browsers.json"
        if browsers_json.exists():
            data = json.loads(browsers_json.read_text(encoding="utf-8"))
            for entry in data.get("browsers", []):
                if entry.get("name") == "chromium":
                    rev = entry.get("revision") or entry.get("browserVersion") or "unknown"
                    return f"chromium-{rev}"
    except Exception:
        pass
    try:
        return f"playwright-{version('playwright')}"
    except PackageNotFoundError:
        return "chromium-unknown"


def get_git_commit(cwd: Optional[str] = None) -> str:
    """Return the current git commit SHA."""
    try:
        res = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
        )
        return res.stdout.strip()
    except Exception:
        return "unknown"


def write_manifest(manifest: RunManifest, base_dir: str = "runs") -> str:
    """Write sanitized run manifest to ``{base_dir}/{run_id}/manifest.json``."""
    run_dir = Path(base_dir) / manifest.run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    manifest_file = run_dir / "manifest.json"
    manifest_dict = manifest.model_dump(mode="json")

    raw_json = json.dumps(manifest_dict, indent=2)
    clean_json = _SECRET_PATTERN.sub("[REDACTED_API_KEY]", raw_json)
    manifest_file.write_text(clean_json, encoding="utf-8")
    return str(manifest_file)


def load_manifest(path: str | Path) -> RunManifest:
    """Load and validate a RunManifest from disk."""
    raw = Path(path).read_text(encoding="utf-8")
    return RunManifest.model_validate_json(raw)


def to_report_manifest(manifest: RunManifest) -> ReportManifest:
    """Project a RunManifest into the Agent 4 ReportManifest embedded in reports."""
    return ReportManifest(
        run_id=manifest.run_id,
        model=manifest.model,
        effort=manifest.effort,
        app_url=manifest.app_url,
        mutant_id=manifest.mutant_id,
        document_hash=manifest.document_sha256,
        reqverify_commit=manifest.reqverify_commit,
        total_input_tokens=manifest.total_input_tokens,
        total_output_tokens=manifest.total_output_tokens,
        cost_estimate_usd=manifest.cost_estimate_usd,
        total_duration_s=manifest.total_duration_s,
    )

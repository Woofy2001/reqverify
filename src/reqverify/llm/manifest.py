"""Backward-compatible re-export shim for RunManifest (canonical definition in reqverify.schemas.manifest)."""

from reqverify.schemas.manifest import (
    RunManifest,
    get_git_commit,
    get_installed_package_versions,
    get_playwright_browser_build,
    load_manifest,
    to_report_manifest,
    write_manifest,
)

__all__ = [
    "RunManifest",
    "get_git_commit",
    "get_installed_package_versions",
    "get_playwright_browser_build",
    "load_manifest",
    "to_report_manifest",
    "write_manifest",
]

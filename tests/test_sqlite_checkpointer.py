"""Tests for SQLite Checkpointer and RunManifest schema engine (Step 8.1, Invariant D5, D8)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from reqverify.checkpointer.sqlite_store import (
    get_checkpointer,
    list_thread_ids,
    make_thread_config,
    make_thread_id,
    sqlite_checkpointer_session,
)
from reqverify.schemas.manifest import (
    RunManifest,
    get_git_commit,
    get_installed_package_versions,
    load_manifest,
    write_manifest,
)


class _DummyState(TypedDict, total=False):
    step: int
    condition_id: str
    status: str


def test_checkpointer_saves_and_resumes_state(tmp_path: Path) -> None:
    """Verifies condition state is persisted to SQLite by thread_id and reloaded upon resumption."""
    db_file = tmp_path / "checkpoints.sqlite"
    run_id = "run-cp-001"
    cond_id = "REQ-01.1-abcd1234"
    thread_id = make_thread_id(run_id, cond_id)
    assert thread_id == f"{run_id}:{cond_id}"

    builder = StateGraph(_DummyState)
    builder.add_node(
        "step_one",
        lambda s: {"step": s.get("step", 0) + 1, "status": "probed"},
    )
    builder.add_edge(START, "step_one")
    builder.add_edge("step_one", END)

    # First session: invoke and save checkpoint to SQLite
    with sqlite_checkpointer_session(db_file) as saver1:
        graph1 = builder.compile(checkpointer=saver1)
        cfg = make_thread_config(run_id, cond_id, recursion_limit=25)
        result = graph1.invoke({"step": 0, "condition_id": cond_id}, cfg)
        assert result["step"] == 1
        assert result["status"] == "probed"
        assert thread_id in list_thread_ids(saver1)

    # Second session (new connection / process restart): load checkpointed state
    saver2 = get_checkpointer(db_file)
    try:
        graph2 = builder.compile(checkpointer=saver2)
        resumed = graph2.get_state(make_thread_config(run_id, cond_id))
        assert resumed.values["condition_id"] == cond_id
        assert resumed.values["step"] == 1
        assert resumed.values["status"] == "probed"
        assert resumed.next == ()
    finally:
        saver2.conn.close()


def test_manifest_schema_validation(tmp_path: Path) -> None:
    """Validates that manifest.json records git commit, model, effort, doc SHA-256, tokens, and latency."""
    sdk_versions = get_installed_package_versions()
    assert "langgraph" in sdk_versions
    assert "pydantic" in sdk_versions

    commit = get_git_commit()
    manifest = RunManifest(
        run_id="run-manifest-08",
        model="claude-sonnet-5-5",
        effort="medium",
        app_url="http://localhost:3000",
        requirements_path="eval/ground_truth/requirements.md",
        sdk_versions=sdk_versions,
        playwright_browser_build="chromium-1248",
        reqverify_commit=commit,
        sut_commit="clean",
        mutant_id="clean",
        document_sha256="a" * 64,
        total_input_tokens=4500,
        total_output_tokens=1500,
        cost_estimate_usd=0.024,
        total_duration_s=14.82,
        cache_hit_ratio=0.25,
        response_ids=["msg_01", "msg_02"],
    )

    assert manifest.total_tokens == 6000
    assert manifest.reqverify_commit == commit

    manifest_path = write_manifest(manifest, base_dir=str(tmp_path / "runs"))
    assert Path(manifest_path).exists()

    raw = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    assert raw["run_id"] == "run-manifest-08"
    assert raw["model"] == "claude-sonnet-5-5"
    assert raw["effort"] == "medium"
    assert raw["document_sha256"] == "a" * 64
    assert raw["total_input_tokens"] == 4500
    assert raw["total_output_tokens"] == 1500
    assert raw["total_tokens"] == 6000
    assert raw["total_duration_s"] == 14.82
    assert raw["response_ids"] == ["msg_01", "msg_02"]

    reloaded = load_manifest(manifest_path)
    assert reloaded.run_id == manifest.run_id
    assert reloaded.total_tokens == 6000

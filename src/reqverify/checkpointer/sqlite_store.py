"""SQLite-backed LangGraph checkpointer keyed by ``thread_id = f"{run_id}:{condition_id}"``."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, List, Union

from langgraph.checkpoint.sqlite import SqliteSaver


def make_thread_id(run_id: str, condition_id: str) -> str:
    """Return canonical LangGraph checkpoint thread identifier (Invariant D5, D8)."""
    return f"{run_id}:{condition_id}"


def make_thread_config(
    run_id: str,
    condition_id: str,
    *,
    recursion_limit: int = 25,
) -> Dict[str, Any]:
    """Build RunnableConfig dict with per-condition thread_id and recursion_limit."""
    return {
        "configurable": {"thread_id": make_thread_id(run_id, condition_id)},
        "recursion_limit": recursion_limit,
    }


def get_checkpointer(db_path: Union[str, Path] = "checkpoints.db") -> SqliteSaver:
    """Create and initialize a SqliteSaver bound to ``db_path``.

    Callers owning long-lived savers should close ``saver.conn`` when finished,
    or use :func:`sqlite_checkpointer_session`.
    """
    path_str = str(db_path)
    if path_str != ":memory:":
        Path(path_str).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path_str, check_same_thread=False)
    saver = SqliteSaver(conn)
    saver.setup()
    return saver


@contextmanager
def sqlite_checkpointer_session(
    db_path: Union[str, Path] = "checkpoints.db",
) -> Iterator[SqliteSaver]:
    """Context manager yielding an initialized SqliteSaver and closing its connection on exit."""
    saver = get_checkpointer(db_path)
    try:
        yield saver
    finally:
        saver.conn.close()


def list_thread_ids(saver: SqliteSaver) -> List[str]:
    """Return sorted unique thread_ids stored in the SQLite checkpointer."""
    seen: set[str] = set()
    for checkpoint_tuple in saver.list(None):
        tid = checkpoint_tuple.config.get("configurable", {}).get("thread_id")
        if tid:
            seen.add(str(tid))
    return sorted(seen)

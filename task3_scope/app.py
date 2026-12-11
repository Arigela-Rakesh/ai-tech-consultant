"""Task 3 API and approval-gated proposal export."""
from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from common.claude import MODE
from common.http import Problem, database, required, serve
from task3_scope.pipeline import build

DB = "scope.sqlite"
SAMPLES = {"discovery", "payments", "followup"}


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def setup() -> None:
    with database(DB, True) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS packages (
            project TEXT NOT NULL, version INTEGER NOT NULL, base INTEGER,
            transcript TEXT NOT NULL, data TEXT NOT NULL, created_at TEXT NOT NULL,
            reviewer TEXT, approved_at TEXT,
            PRIMARY KEY(project, version)
        );
        """)


def unpack(row: Any) -> dict[str, Any]:
    fields = dict(row)
    fields.pop("transcript")
    return {**fields, **json.loads(fields.pop("data"))}


def latest_approved(db: Any, project: str) -> Any:
    return db.execute(
        "SELECT * FROM packages WHERE project=? AND approved_at IS NOT NULL ORDER BY version DESC LIMIT 1",
        (project,),
    ).fetchone()


def create(body: dict[str, Any]) -> dict[str, Any]:
    project = required(body, "project", 90)
    text = required(body, "transcript", 45_000)
    followup = body.get("followup", False)
    if type(followup) is not bool:
        raise Problem(400, "followup must be a boolean.")
    with database(DB) as db:
        approved = latest_approved(db, project)
        head = db.execute("SELECT COALESCE(max(version),0) FROM packages WHERE project=?", (project,)).fetchone()[0]
    if followup and approved is None:
        raise Problem(409, "Approve a baseline for this project before adding a follow-up.")
    if approved and not followup:
        raise Problem(409, "An approved baseline exists. Mark this meeting as a follow-up.")
    base = approved["version"] if approved else None
    revision = head + 1
    data = asyncio.run(build(project, text, unpack(approved) if approved else None, revision))
    with database(DB, True) as db:
        current = db.execute("SELECT COALESCE(max(version),0) FROM packages WHERE project=?", (project,)).fetchone()[0]
        baseline = latest_approved(db, project)
        if current != head or (baseline["version"] if baseline else None) != base:
            raise Problem(409, "Project changed during analysis. Retry against the current version.")
        db.execute(
            "INSERT INTO packages(project,version,base,transcript,data,created_at) VALUES (?,?,?,?,?,?)",
            (project, revision, base, text, json.dumps(data), stamp()),
        )
        return unpack(db.execute("SELECT * FROM packages WHERE project=? AND version=?", (project, revision)).fetchone())


def selection(body: dict[str, Any]) -> tuple[str, int]:
    project = required(body, "project", 90)
    version = body.get("version")
    if type(version) is not int or version < 1:
        raise Problem(400, "version must be a positive integer.")
    return project, version


def approve(body: dict[str, Any]) -> dict[str, Any]:
    project, version = selection(body)
    reviewer = required(body, "reviewer", 90)
    with database(DB, True) as db:
        row = db.execute("SELECT * FROM packages WHERE project=? AND version=?", (project, version)).fetchone()
        if row is None:
            raise Problem(404, "Project version not found.")
        if row["approved_at"]:
            return unpack(row)
        approved = latest_approved(db, project)
        if (approved["version"] if approved else None) != row["base"]:
            raise Problem(409, "The baseline changed. Build a new revision before approving.")
        if not json.loads(row["data"])["scope"]:
            raise Problem(409, "Add a deliverable before approval.")
        db.execute("UPDATE packages SET reviewer=?,approved_at=? WHERE project=? AND version=?",
                   (reviewer, stamp(), project, version))
        return unpack(db.execute("SELECT * FROM packages WHERE project=? AND version=?", (project, version)).fetchone())


def export(body: dict[str, Any]) -> dict[str, Any]:
    project, version = selection(body)
    with database(DB) as db:
        row = db.execute("SELECT * FROM packages WHERE project=? AND version=?", (project, version)).fetchone()
        if row is None:
            raise Problem(404, "Project version not found.")
        if row["approved_at"] is None:
            raise Problem(409, "Approve this version before exporting the client proposal.")
    return {"project": project, "version": version, "proposal": unpack(row)["proposal"],
            "reviewer": row["reviewer"], "approved_at": row["approved_at"]}


def dispatch(verb: str, path: str, body: dict[str, Any]) -> Any:
    if verb == "GET" and path == "/health":
        return {"status": "ok", "mode": MODE}
    if verb == "GET" and path == "/v1/projects":
        with database(DB) as db:
            return {"versions": [unpack(row) for row in db.execute(
                "SELECT * FROM packages ORDER BY created_at DESC,version DESC LIMIT 100"
            )]}
    example = re.fullmatch(r"/v1/examples/(\w+)", path)
    if verb == "GET" and example and example[1] in SAMPLES:
        name = example[1]
        return {"project": "Harbor Local Directory" if name != "payments" else "Oakwell Member Network",
                "followup": name == "followup",
                "transcript": (Path(__file__).with_name("transcripts") / f"{name}.txt").read_text(encoding="utf-8")}
    if verb == "POST" and path == "/v1/packages":
        try:
            return create(body)
        except ValueError as exc:
            raise Problem(422, str(exc)) from exc
    if verb == "POST" and path == "/v1/approve":
        return approve(body)
    if verb == "POST" and path == "/v1/export":
        return export(body)
    raise Problem(404, "Route or record not found.")


if __name__ == "__main__":
    setup()
    serve(int(os.getenv("SCOPE_PORT", "8003")), dispatch)

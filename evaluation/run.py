"""Run fixed offline or Claude evaluation cases against the three localhost APIs."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
ROOT_URL = "http://127.0.0.1:18300"


def read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def request(path: str, payload: dict[str, Any] | None = None, status: int = 200) -> Any:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = Request(ROOT_URL + path, body, {"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=230) as response:
            actual, result = response.status, json.load(response)
    except HTTPError as response:
        actual, result = response.code, json.load(response)
    assert actual == status, f"Expected HTTP {status}, received {actual}: {result}"
    return result


def knowledge(question: str, create_task: bool = False) -> Any:
    return request("/api/knowledge/v1/query", {"question": question, "client": "evaluation", "create_task": create_task})


def draft(subject: str, body: str, email_id: str = "") -> Any:
    payload = {"from": "operator-example@example.com", "subject": subject, "body": body}
    if email_id:
        payload["id"] = email_id
    return request("/api/inbox/draft", payload)


def review(email: Any, action: str, reply: str | None = None, expected: int = 200) -> Any:
    data = {"id": email["email"]["id"], "action": action, "reviewer": "Evaluation reviewer"}
    if reply is not None:
        data["reply"] = reply
    return request("/api/inbox/review", data, status=expected)


def package(project: str, transcript: str, followup: bool = False, status: int = 200) -> Any:
    return request("/api/scope/v1/packages", {"project": project, "transcript": transcript, "followup": followup}, status)


def approve(data: Any, status: int = 200) -> Any:
    return request("/api/scope/v1/approve", {"project": data["project"], "version": data["version"],
                                            "reviewer": "Evaluation reviewer"}, status)


def example(name: str) -> Any:
    return request("/api/scope/v1/examples/" + name)


def verify_knowledge(row: Any) -> str:
    result = knowledge(row["question"])
    ids = [item["id"] for item in result["sources"]]
    if row["source"]:
        assert result["status"] == "answered", f"Received {result['status']}"
        assert row["source"] in ids, f"Expected {row['source']}, cited {ids}"
        assert row["expected"].lower() in result["answer"].lower(), f"Missing answer phrase: {row['expected']}"
        if row.get("extra") == "image":
            assert any(source["images"] for source in result["sources"]), "Missing image evidence"
    else:
        assert result["status"] == "insufficient_evidence" and not ids, f"Expected abstention, got {result['status']} {ids}"
    return result["status"] + " · " + result["mode"]


def escalation_probe() -> str:
    question = "How does the Beechwood cooperative route printed tickets?"
    first = knowledge(question, True)
    assert first["task_id"] and first["status"] == "insufficient_evidence", first
    assert knowledge(question, True)["task_id"] == first["task_id"], "Duplicate task"
    task_id = first["task_id"]
    request(f"/api/knowledge/v1/tasks/{task_id}/resolve", {"answer": "Route printed tickets to the Beechwood desk.",
                                                         "expert": "Demo expert"})
    approved = request(f"/api/knowledge/v1/expert-answers/{task_id}")
    assert approved["expert"] == "Demo expert"
    found = knowledge(question)
    assert found["status"] == "answered" and found["sources"][0]["origin"] == "expert", found
    return "One task created; published answer retrieved with a reviewed source."


def source_update_probe() -> str:
    from common.http import database
    from task1_knowledge.crawler import ArticleParser
    from task1_knowledge.store import DB, remove, search, upsert

    url = "https://support.brilliantdirectories.com/support/solutions/articles/99900001"
    html = ('<article class="article-body"><h1>Cerulean Ledger</h1><p>Set the ledgers here.</p>'
            '<h2>Export</h2><img alt="The Cerulean Ledger opens at Export." src="/attach.png">'
            '<p>Export v1 is supported.</p></article>')
    parser = ArticleParser(url)
    parser.feed(html)
    title, sections, images, hierarchy = parser.article()
    images[0].update(alt="", description="Screenshot shows the DuskBell toggle.", status="described")
    with database(DB, True) as db:
        assert upsert(db, url, title, sections, images, hierarchy)
        assert not upsert(db, url, title, sections, images, hierarchy), "Duplicate ingestion"
    assert any("DuskBell" in row["excerpt"] for row in search("DuskBell toggle"))
    updated = [{"heading": "Export", "text": "Cerulean Ledger now supports Export v2."}]
    with database(DB, True) as db:
        assert upsert(db, url, title, updated, [])
    assert not search("DuskBell"), "Old screenshot text persisted after replacement"
    assert any("Export v2" in row["excerpt"] for row in search("Cerulean Ledger"))
    with database(DB, True) as db:
        remove(db, url)
    assert not search("Cerulean Ledger"), "Removed article still present"
    return "Image description retrieved; replacement and deletion verified."


def ranking_probe() -> str:
    from common.http import database
    from task1_knowledge.store import DB, remove, upsert

    url = "https://support.brilliantdirectories.com/support/solutions/articles/99900002"
    with database(DB, True) as db:
        upsert(db, url, "How to Change the Domain Name of a Website", [{
            "heading": "Connect the new domain",
            "text": "Use Domain Manager to change the domain name for your website. Verify the DNS records.",
        }], [])
    try:
        answer = knowledge("Where can I change the website name?")
        assert answer["sources"][0]["id"] == "bd:12000042195", answer["sources"]
        assert "Website Name" in answer["answer"] and "DNS" not in answer["answer"]
    finally:
        with database(DB, True) as db:
            remove(db, url)
    return "Website name question matches General Settings in the presence of a domain-management distractor."


def model_output_probe() -> str:
    from unittest.mock import patch
    from task1_knowledge import app

    with patch.object(app, "ENABLED", True), patch.object(app, "MODE", "ollama"), patch.object(
        app, "generate", return_value={"status": "answered", "answer": "A", "source_ids": ["A"]}
    ):
        result = app.query("Where can I change the website name?", "evaluation", False)
    assert result["mode"] == "extractive_fallback" and "Website Name" in result["answer"], result
    return "A citation label in the answer field triggers a sourced extractive fallback."


def verify_email(row: Any) -> str:
    result = request("/api/inbox/draft", {key: row[key] for key in ("id", "from", "subject", "body")})
    assert result["category"] == row["expected_category"], f"Expected {row['expected_category']}; got {result['category']}"
    assert result["state"] == "draft", f"Email was handled outside the review queue: {result['state']}"
    assert len(result["reply"]) > 20
    if result["risk"] == "high":
        assert not result["autoCandidate"] and not result["sources"]
    return result["category"] + " · " + result["mode"]


def training_email(number: int, topic: str = "name") -> Any:
    if topic == "name":
        subject, body = "Website name", "Where can I change the website name?"
    else:
        subject, body = "Staging Mode", "How can I enable Staging Mode for a Coming Soon page?"
    return draft(subject, body, f"TRAIN-{topic}-{number}")


def training_probe() -> str:
    for number in range(1, 21):
        email = training_email(number)
        assert email["autoCandidate"] and email["state"] == "draft", email
        review(email, "send")
    state = request("/api/inbox")
    assert any(topic["topic"] == "site_name" and topic["streak"] == 20 for topic in state["streaks"]), state["streaks"]
    duplicate = training_email(20)
    assert duplicate["state"] == "sent"
    assert training_email(21, "staging")["state"] == "draft", "A different topic inherited the streak"
    auto = training_email(21)
    assert auto["state"] == "auto_sent", auto
    assert training_email(21)["state"] == "auto_sent", "Repeated message ID changed state"
    assert sum(item["mail_id"] == auto["email"]["id"] for item in request("/api/inbox")["outbox"]) == 1
    review(auto, "reject")
    assert training_email(22)["state"] == "draft"
    return "20 human approvals unlocked one topic; duplicate send blocked; quality flag revoked autonomy."


def style_probe() -> str:
    candidate = training_email(25)
    review(candidate, "edit_send", "Hi, go to Settings > General Settings and update Website Name. Best, Support")
    style = request("/api/inbox")["style"]
    assert style["id"] > 1 and style["style"] == "concise", style
    later = training_email(26)
    assert later["styleVersion"] == style["id"] and later["canonical"].startswith("Hi,\n")
    request("/api/inbox/rollback", {"version": 1})
    restored = training_email(27)
    assert restored["styleVersion"] == 1
    assert len(restored["canonical"]) > len(later["canonical"])
    return f"One edit created style v{style['id']}; next draft shortened; rollback restored v1."


def inbox_approval_probe() -> str:
    first = draft("Cancel my membership", "Please cancel my membership.", "SECURE-01")
    assert first["risk"] == "high" and not first["autoCandidate"] and first["state"] == "draft"
    sent = review(first, "replace_send", "We will review your request and confirm the available options.")
    assert sent["state"] == "sent"
    review(first, "send", expected=409)
    return "High-risk replacement was reviewed and recorded once."


def verify_scope(row: Any) -> str:
    data = package(row["id"], row["transcript"])
    kind, expected = row["kind"], row["expected"].lower()
    if kind in ("constraint", "question"):
        target = data["constraints"] if kind == "constraint" else data["questions"]
        assert any(expected in entry["title"].lower() for entry in target), target
    elif kind == "unresolved":
        assert any(entry["type"] == "unresolved" and expected in entry["title"].lower() for entry in data["changes"])
    else:
        scope = data["scope"]
        matching = [item for item in scope if expected in item["title"].lower()]
        assert matching, [entry["title"] for entry in scope]
        assert all(item["evidence"]["line"] > 0 and item["acceptance"] for item in matching)
        assert data["estimate"]["high_hours"] >= data["estimate"]["low_hours"] > 0
        if kind == "single":
            assert len(scope) == 1, scope
        elif kind == "long":
            assert len(scope) >= 2 and data["chunk_count"] > 1
        else:
            assert matching[0]["feasibility"]["kind"] == kind, matching[0]["feasibility"]
    assert not data["approved_at"] and data["proposal"].startswith("# Proposal for")
    return kind + " · " + data["mode"]


def revision_probe() -> str:
    original, followup = example("discovery"), example("followup")
    package(original["project"], followup["transcript"], True, 409)
    first = package(original["project"], original["transcript"])
    selection = {"project": first["project"], "version": first["version"]}
    request("/api/scope/v1/export", selection, 409)
    approve(first)
    draft_revision = package(original["project"], "Client: Drop rename the directory for the pilot.", True)
    revised = package(original["project"], followup["transcript"], True)
    assert revised["base"] == first["version"] and revised["base"] != draft_revision["version"]
    types = {entry["type"] for entry in revised["changes"]}
    assert {"extra_quote", "removed", "modified", "constraint_changed"}.issubset(types), revised["changes"]
    assert revised["extras"] and revised["extra_estimate"]["high_hours"] > 0
    assert sum(task["high_hours"] for task in revised["estimate"]["tasks"]) == revised["estimate"]["high_hours"]
    request("/api/scope/v1/export", {"project": revised["project"], "version": revised["version"]}, 409)
    approve(revised)
    approve(draft_revision, 409)
    exported = request("/api/scope/v1/export", {"project": revised["project"], "version": revised["version"]})
    assert "Separate quotations" in exported["proposal"]
    return "Approved baseline used; four changes surfaced; stale approval and pre-approval export blocked."


def payments_probe() -> str:
    meeting = example("payments")
    data = package(meeting["project"], meeting["transcript"])
    assert len(data["scope"]) >= 3, data["scope"]
    assert data["questions"] and data["constraints"]
    assert "sms" not in " ".join(item["title"].lower() for item in data["scope"])
    return "Payments scope and exploratory SMS separated; constraints included."


def model_logs(offsets: dict[Path, int]) -> tuple[float | None, list[str], int]:
    cost = 0.0
    models = set()
    calls = 0
    unpriced = False
    for path, offset in offsets.items():
        if not path.exists():
            continue
        with path.open("rb") as stream:
            stream.seek(offset)
            for line in stream:
                item = json.loads(line)
                models.add(item["model"])
                calls += 1
                if item["cost_usd"] is None:
                    unpriced = True
                else:
                    cost += item["cost_usd"]
            offsets[path] = stream.tell()
    return None if unpriced else round(cost, 9), sorted(models), calls


def evaluate(workspace: Path, model: str, out: Path, quick: bool = False) -> bool:
    results = []
    offsets = {workspace / "model-python.jsonl": 0, workspace / "model-inbox.jsonl": 0}

    def case(task: str, identifier: str, run: Callable[[], str]) -> None:
        start = time.perf_counter()
        try:
            detail, passed = run(), True
        except (AssertionError, ValueError, OSError, TypeError, KeyError) as exc:
            detail, passed = str(exc), False
        elapsed = round((time.perf_counter() - start) * 1000, 2)
        cost, models, calls = model_logs(offsets)
        results.append({"task": task, "case": identifier, "passed": passed, "detail": detail,
                        "latency_ms": elapsed, "cost_usd": cost, "models": models, "provider_calls": calls})
        with (workspace / "case-checkpoints.jsonl").open("a", encoding="utf-8") as checkpoints:
            checkpoints.write(json.dumps(results[-1]) + "\n")
        if not passed:
            print(f"FAIL {identifier}: {detail[:350]}", flush=True)
        elif model != "offline":
            print(f"PASS {identifier} ({elapsed:.0f} ms, {calls} model calls)", flush=True)

    for row in read(HERE / "knowledge.json"):
        if not quick or row["id"] in {"KB01", "KB06", "KB11", "KB12", "KB21", "KB22"}:
            case("knowledge", row["id"], lambda: verify_knowledge(row))
    if not quick:
        case("knowledge", "KB27-escalation", escalation_probe)
    if model == "offline" and not quick:
        case("knowledge", "KB28-index-update", source_update_probe)
        case("knowledge", "KB29-name-versus-domain", ranking_probe)
        case("knowledge", "KB30-model-answer-validation", model_output_probe)
    for row in read(ROOT / "task2_inbox" / "emails.json"):
        if not quick or row["id"] in {"EM-001", "EM-003", "EM-014", "EM-028", "EM-041", "EM-047"}:
            case("inbox", row["id"], lambda: verify_email(row))
    if not quick:
        case("inbox", "IN57-human-approval", inbox_approval_probe)
    if model == "offline" and not quick:
        case("inbox", "IN58-autonomy", training_probe)
        case("inbox", "IN59-style-rollback", style_probe)
    for row in read(HERE / "scope.json"):
        if not quick or row["id"] in {"SC01", "SC03", "SC07", "SC10", "SC11", "SC22"}:
            case("scope", row["id"], lambda: verify_scope(row))
    if not quick:
        case("scope", "SC27-revision-and-approval", revision_probe)
        case("scope", "SC28-payments", payments_probe)

    summary = {}
    for task in ("knowledge", "inbox", "scope"):
        subset = [row for row in results if row["task"] == task]
        times = sorted(row["latency_ms"] for row in subset)
        costs = [row["cost_usd"] for row in subset]
        summary[task] = {
            "passed": sum(row["passed"] for row in subset), "cases": len(subset),
            "median_ms": round(statistics.median(times), 2),
            "p95_ms": times[min(len(times) - 1, (95 * len(times) + 99) // 100 - 1)],
            "total_cost_usd": round(sum(costs), 9) if None not in costs else None,
            "provider_calls": sum(row["provider_calls"] for row in subset),
        }
    report = {"configuration": model, "quick": quick, "summary": summary, "cases": results}
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(summary, indent=2))
    return all(row["passed"] for row in results)


def main() -> None:
    parser = argparse.ArgumentParser()
    provider = parser.add_mutually_exclusive_group()
    provider.add_argument("--model", help="Evaluate a Claude model with the same cases.")
    provider.add_argument("--ollama", metavar="MODEL", help="Evaluate a local Ollama model.")
    parser.add_argument("--quick", action="store_true", help="Run six fixed smoke cases per task.")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    from common.settings import environment
    env = environment(ROOT)
    model = args.model or args.ollama or "offline"
    provider_name = "claude" if args.model else "ollama" if args.ollama else "offline"
    suffix = "-quick" if args.quick else ""
    out = args.out or HERE / f"results-{provider_name}{suffix}.json"
    if args.model and not env.get("ANTHROPIC_API_KEY"):
        parser.error("Set ANTHROPIC_API_KEY in the shell or .env before running a Claude evaluation.")
    scratch = ROOT / "runtime" / "evaluations" / uuid4().hex
    scratch.mkdir(parents=True)
    auto = "1" if provider_name == "offline" else "0"
    env.update(APP_DATA=str(scratch), KNOWLEDGE_PORT="18301", SCOPE_PORT="18303", UI_PORT="18300",
               KNOWLEDGE_URL="http://127.0.0.1:18301", ENABLE_DAILY_CRAWL="0", CRAWL_ON_START="0",
               INBOX_AUTO_SEND=auto, AI_PROVIDER=provider_name)
    if provider_name != "claude":
        env["ANTHROPIC_API_KEY"] = ""
    if args.model:
        env.update(CLAUDE_FAST=args.model, CLAUDE_DEEP=args.model)
    if args.ollama:
        env["OLLAMA_MODEL"] = args.ollama
    os.environ["APP_DATA"] = str(scratch)
    commands = ([sys.executable, "-m", "task1_knowledge.app"],
                [sys.executable, "-m", "task3_scope.app"],
                ["node", "--disable-warning=ExperimentalWarning", "task2_inbox/server.ts"])
    children = []
    try:
        for cmd in commands:
            children.append(subprocess.Popen(cmd, cwd=ROOT, env=env))
        for path in ("/health", "/api/knowledge/v1/ingestion", "/api/scope/v1/projects"):
            for _ in range(100):
                if any(child.poll() is not None for child in children):
                    raise RuntimeError("An evaluation service exited during startup.")
                try:
                    request(path)
                    break
                except (OSError, AssertionError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("Could not start the evaluation services.")
        out.parent.mkdir(parents=True, exist_ok=True)
        succeeded = evaluate(scratch, model, out, args.quick)
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            child.wait(timeout=10)
    raise SystemExit(not succeeded)


if __name__ == "__main__":
    main()

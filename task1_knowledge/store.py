"""SQLite article index and reviewed expert answers."""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from common.http import database

DB = "knowledge.sqlite"
STOP = set("a an and are as at be by can could do does for from get how i in is it my of on or our please should so that the their this to up use was we what when where which who will with would you your customer configure connect change edit update help tell types within show enable set need support possible about admin settings opening access".split())
ALIASES = {
    "colour": "color", "rename": "name", "named": "name", "branding": "brand", "logos": "logo",
    "bulk": "import", "upload": "import", "spreadsheet": "csv", "visitors": "visitor",
    "billing": "payment", "gateway": "processor", "processors": "processor", "payments": "payment",
    "captcha": "recaptcha", "spam": "recaptcha", "privacy": "consent",
    "staged": "staging", "hidden": "visibility", "searchable": "visibility",
    "sender": "from_email", "refunds": "refund", "postcode": "zip", "postal": "zip",
    "profiles": "profile", "categories": "category", "results": "result",
    "members": "member", "plans": "plan", "logos": "logo", "images": "image",
    "upgrades": "upgrade", "geocoding": "geocode", "locations": "location",
    "crawlers": "crawler", "webhooks": "webhook", "invoices": "invoice",
}

def tokens(text: str) -> list[str]:
    terms = re.findall(r"[a-z0-9]{2,}", text.lower())
    return [ALIASES.get(term, term) for term in terms if term not in STOP]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def source_id(url: str) -> str:
    match = re.search(r"/solutions/articles/(\d+)", urlsplit(url).path)
    if match:
        return "bd:" + match.group(1)
    return hashlib.sha256(url.encode()).hexdigest()[:24]


def start() -> None:
    with database(DB) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS articles (
            id TEXT PRIMARY KEY, url TEXT NOT NULL, title TEXT NOT NULL,
            sections TEXT NOT NULL, images TEXT NOT NULL, digest TEXT NOT NULL,
            origin TEXT NOT NULL, indexed_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS manifest (
            url TEXT PRIMARY KEY, revision TEXT NOT NULL, etag TEXT, modified TEXT,
            status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
            checked_at TEXT, error TEXT
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
            article_id UNINDEXED, heading UNINDEXED, title, content, keywords, images UNINDEXED
        );
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY, question TEXT NOT NULL, task_key TEXT NOT NULL,
            reason TEXT NOT NULL, evidence TEXT NOT NULL, created_at TEXT NOT NULL,
            resolved_at TEXT, UNIQUE(task_key)
        );
        CREATE TABLE IF NOT EXISTS expert_answers (
            id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
            answer TEXT NOT NULL, expert TEXT NOT NULL, source_url TEXT, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
    with database(DB, True) as db:
        if db.execute("SELECT 1 FROM metadata WHERE key='seed_initialized'").fetchone():
            return
        seed = json.loads(Path(__file__).with_name("seed.json").read_text(encoding="utf-8"))
        for item in seed:
            upsert(db, item["url"], item["title"], [{"heading": "Quick reference", "text": item["text"]}],
                   item.get("images", []), item.get("keywords", ""), "seed")
        db.execute("INSERT INTO metadata VALUES ('seed_initialized', '1')")


def upsert(db: Any, url: str, title: str, sections: list[dict[str, Any]],
           images: list[dict[str, Any]], keywords: str = "", origin: str = "crawl") -> bool:
    article_id = source_id(url)
    payload = json.dumps([2, title, sections, images, keywords], ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(payload.encode()).hexdigest()
    current = db.execute("SELECT digest FROM articles WHERE id=?", (article_id,)).fetchone()
    if current and current["digest"] == digest:
        return False
    db.execute("DELETE FROM chunks WHERE article_id=?", (article_id,))
    db.execute(
        "INSERT OR REPLACE INTO articles VALUES (?,?,?,?,?,?,?,?)",
        (article_id, url, title, json.dumps(sections), json.dumps(images), digest, origin, now()),
    )
    for index, section in enumerate(sections):
        related = [img for img in images if img.get("section", 0) == index]
        screenshot_text = " ".join(
            img.get("alt") or (f"Unverified caption: {img['description']}" if img.get("description") else "")
            for img in related
        )
        words = (section["text"] + (" Screenshot evidence: " + screenshot_text if screenshot_text.strip() else "")).split()
        for offset in range(0, len(words), 175):
            content = " ".join(words[offset:offset + 200])
            search_terms = " ".join(tokens(" ".join([title, section["heading"], content, keywords])))
            db.execute("INSERT INTO chunks VALUES (?,?,?,?,?,?)",
                       (article_id, section["heading"], title, content, search_terms, json.dumps(related)))
            if offset + 200 >= len(words):
                break
    return True


def remove(db: Any, url: str) -> None:
    article_id = source_id(url)
    db.execute("DELETE FROM chunks WHERE article_id=?", (article_id,))
    db.execute("DELETE FROM articles WHERE id=?", (article_id,))


def search(question: str, limit: int = 6) -> list[dict[str, Any]]:
    terms = list(dict.fromkeys(tokens(question)))[:32]
    if not terms:
        return []
    expression = " OR ".join(f'"{term}"' for term in terms)
    phrases = [" ".join(terms[i:i + 2]) for i in range(len(terms) - 1)][:9]
    select = """
        SELECT c.rowid AS chunk_id, c.*, a.url, a.origin, bm25(chunks,0,0,3,1,2,0) AS score
        FROM chunks c JOIN articles a ON a.id=c.article_id
        WHERE chunks MATCH ? ORDER BY score LIMIT ?
    """
    with database(DB) as db:
        rows = {row["chunk_id"]: row for row in db.execute(select, (expression, 65))}
        if phrases:
            exact = " OR ".join(f'keywords : "{phrase}"' for phrase in phrases)
            for row in db.execute(select, (exact, 100)):
                rows.setdefault(row["chunk_id"], row)
    normalized = set(terms)
    found: dict[str, dict[str, Any]] = {}
    ranked: list[tuple[float, dict[str, Any]]] = []
    for row in rows.values():
        title_terms = tokens(row["title"])
        title = set(title_terms)
        heading = " ".join(tokens(row["heading"]))
        intro = " ".join(tokens(row["content"])[:18])
        title_text = " ".join(title_terms)
        label, colon, _ = row["content"].partition(":")
        field_label = " ".join(tokens(label)) if colon and len(label) < 75 else ""
        keywords = " " + row["keywords"] + " "
        index = set(row["keywords"].split())
        covered = normalized & index
        coverage = len(covered) / len(normalized)
        if not covered:
            continue
        if row["origin"] == "expert" and SequenceMatcher(
            None, " ".join(tokens(question)), " ".join(tokens(row["title"]))
        ).ratio() < 0.78:
            continue
        phrase_score = max((
            11 if phrase == field_label else
            7 if f" {phrase} " in f" {heading} " else
            6 if f" {phrase} " in f" {title_text} " else
            5 if f" {phrase} " in f" {intro} " else
            1.3 if f" {phrase} " in keywords else 0
            for phrase in phrases
        ), default=0)
        images = json.loads(row["images"])
        screenshot_score = 2 if images and normalized.intersection(("screenshot", "image", "visible", "numbered")) else 0
        score = (coverage * 7 + len(normalized & title) * 0.7 + phrase_score * coverage +
                 screenshot_score - row["score"] * 0.08)
        ranked.append((score, {"id": row["article_id"], "url": row["url"], "title": row["title"],
                               "section": row["heading"], "excerpt": row["content"],
                               "images": images, "coverage": round(coverage, 3),
                               "matched_terms": len(covered), "origin": row["origin"]}))
    for _, evidence in sorted(ranked, key=lambda pair: pair[0], reverse=True):
        found.setdefault(evidence["id"], evidence)
    return list(found.values())[:limit]


def escalate(question: str, reason: str, evidence: list[dict[str, Any]]) -> int:
    key = " ".join(re.findall(r"\w+", question.lower()))
    with database(DB, True) as db:
        row = db.execute("SELECT id, resolved_at FROM tasks WHERE task_key=?", (key,)).fetchone()
        if row:
            if row["resolved_at"]:
                db.execute("UPDATE tasks SET resolved_at=NULL, reason=?, evidence=? WHERE id=?",
                           (reason, json.dumps(evidence), row["id"]))
            return int(row["id"])
        return int(db.execute(
            "INSERT INTO tasks(question, task_key, reason, evidence, created_at) VALUES (?,?,?,?,?)",
            (question, key, reason, json.dumps(evidence), now()),
        ).lastrowid)


def expert_tasks() -> list[dict[str, Any]]:
    with database(DB) as db:
        return [dict(row) for row in db.execute(
            "SELECT id, question, reason, created_at, resolved_at FROM tasks ORDER BY id DESC LIMIT 100"
        )]


def publish_expert(task_id: int, answer: str, expert: str, url: str) -> dict[str, Any] | None:
    with database(DB, True) as db:
        task = db.execute("SELECT question FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            return None
        version = db.execute(
            "INSERT INTO expert_answers(task_id, answer, expert, source_url, created_at) VALUES (?,?,?,?,?)",
            (task_id, answer, expert, url, now()),
        ).lastrowid
        record_url = f"http://127.0.0.1:{os.getenv('KNOWLEDGE_PORT', '8001')}/v1/expert-answers/{task_id}"
        upsert(db, record_url, task["question"], [{"heading": "Reviewed expert answer", "text": answer}],
               [], origin="expert")
        db.execute("UPDATE tasks SET resolved_at=? WHERE id=?", (now(), task_id))
    return {"task_id": task_id, "version": version, "source_url": record_url}

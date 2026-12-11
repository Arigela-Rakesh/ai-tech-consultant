import { DatabaseSync } from "node:sqlite";
import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { version } from "./agent.ts";
import type { Draft, Email, Style } from "./agent.ts";

export type State = "draft" | "sent" | "auto_sent" | "escalated" | "rejected";
export type Review = "send" | "edit_send" | "replace_send" | "reject" | "escalate";
type Stored = Draft & {state: State; createdAt: string};
type Row = {id: string; payload: string; state: State; created_at: string};
export const dataDir = process.env.APP_DATA ?? "runtime";
mkdirSync(dataDir, {recursive: true});
const db = new DatabaseSync(join(dataDir, "inbox.sqlite"));
db.exec(`
  PRAGMA busy_timeout=10000;
  PRAGMA foreign_keys=ON;
  CREATE TABLE IF NOT EXISTS mail(id TEXT PRIMARY KEY,payload TEXT NOT NULL,state TEXT NOT NULL,created_at TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS review(id INTEGER PRIMARY KEY,mail_id TEXT NOT NULL REFERENCES mail(id),
    action TEXT NOT NULL,reviewer TEXT NOT NULL,reason TEXT NOT NULL,changed INTEGER NOT NULL,created_at TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS outbox(mail_id TEXT PRIMARY KEY REFERENCES mail(id),recipient TEXT NOT NULL,
    body TEXT NOT NULL,simulated INTEGER NOT NULL,created_at TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS autonomy(topic TEXT PRIMARY KEY,streak INTEGER NOT NULL,prompt TEXT NOT NULL,style INTEGER NOT NULL);
  CREATE TABLE IF NOT EXISTS styles(id INTEGER PRIMARY KEY, style TEXT NOT NULL, created_at TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT NOT NULL);
  INSERT OR IGNORE INTO styles VALUES (1,'standard',CURRENT_TIMESTAMP);
  INSERT OR IGNORE INTO settings VALUES ('style','1');
`);
export class InboxError extends Error {
  readonly status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

function transaction<T>(work: () => T): T {
  db.exec("BEGIN IMMEDIATE");
  try {
    const result = work();
    db.exec("COMMIT");
    return result;
  } catch (err) {
    db.exec("ROLLBACK");
    throw err;
  }
}

function decode(row: Row): Stored {
  return {...JSON.parse(row.payload) as Draft, state: row.state, createdAt: row.created_at};
}

export function get(id: string): Stored | undefined {
  const row = db.prepare("SELECT * FROM mail WHERE id=?").get(id) as Row | undefined;
  return row ? decode(row) : undefined;
}

export function existing(email: Email): Stored | undefined {
  const found = get(email.id);
  if (found && (found.email.from !== email.from || found.email.subject !== email.subject || found.email.body !== email.body)) {
    throw new InboxError(409, "This message ID belongs to a different email.");
  }
  return found;
}

export function style(): {id: number; style: Style} {
  const row = db.prepare("SELECT id,style FROM styles WHERE id=(SELECT CAST(v AS INT) FROM settings WHERE k='style')").get();
  return row as {id: number; style: Style};
}

function streak(draft: Draft): number {
  const current = db.prepare("SELECT streak FROM autonomy WHERE topic=? AND prompt=? AND style=?")
    .get(draft.topic, version, draft.styleVersion);
  return Number(current?.streak ?? 0);
}

function setStreak(draft: Draft, value: number): void {
  db.prepare(`INSERT INTO autonomy VALUES (?,?,?,?)
    ON CONFLICT(topic) DO UPDATE SET streak=excluded.streak,prompt=excluded.prompt,style=excluded.style`)
    .run(draft.topic, value, version, draft.styleVersion);
}

function outbox(draft: Draft, body: string): void {
  db.prepare("INSERT INTO outbox VALUES (?,?,?,1,?)")
    .run(draft.email.id, draft.email.from, body, new Date().toISOString());
}

export function save(draft: Draft): Stored {
  return transaction(() => {
    const found = existing(draft.email);
    if (found) return found;
    const canAuto = process.env.INBOX_AUTO_SEND === "1" && draft.autoCandidate &&
      draft.reply === draft.canonical && draft.risk === "low" && draft.styleVersion === style().id &&
      streak(draft) >= 20;
    const state = canAuto ? "auto_sent" : "draft";
    db.prepare("INSERT INTO mail VALUES (?,?,?,?)")
      .run(draft.email.id, JSON.stringify(draft), state, new Date().toISOString());
    if (canAuto) {
      outbox(draft, draft.reply);
      db.prepare("INSERT INTO review(mail_id,action,reviewer,reason,changed,created_at) VALUES (?,?,?,?,0,?)")
        .run(draft.email.id, "auto_send", "system", "20 human approvals and canonical draft match", new Date().toISOString());
    }
    return get(draft.email.id)!;
  });
}

export function review(id: string, action: Review, reviewer: string, final: string | undefined, reason: string): Stored {
  return transaction(() => {
    const draft = get(id);
    if (!draft) throw new InboxError(404, "Email not found.");
    // Record a bad automated outcome as feedback without producing another send.
    if (draft.state === "auto_sent" && action === "reject") {
      setStreak(draft, 0);
      db.prepare("UPDATE mail SET state='escalated' WHERE id=?").run(id);
      db.prepare("INSERT INTO review(mail_id,action,reviewer,reason,changed,created_at) VALUES (?,?,?,?,1,?)")
        .run(id, "auto_quality_failure", reviewer, reason, new Date().toISOString());
      return get(id)!;
    }
    if (draft.state !== "draft") throw new InboxError(409, "This email already has a review outcome.");
    const next: State = action === "replace_send" || action === "edit_send" || action === "send" ? "sent" :
      action === "reject" ? "rejected" : "escalated";
    const body = action === "send" ? draft.reply : final ?? "";
    if (next === "sent" && !body.trim()) throw new InboxError(400, "Enter the reply that should be sent.");
    const normalize = (value: string) => value.replace(/\r\n/g, "\n").trim();
    const changed = next !== "sent" || action === "replace_send" || normalize(body) !== normalize(draft.reply);
    setStreak(draft, !changed && draft.autoCandidate && draft.styleVersion === style().id ? streak(draft) + 1 : 0);
    db.prepare("INSERT INTO review(mail_id,action,reviewer,reason,changed,created_at) VALUES (?,?,?,?,?,?)")
      .run(id, action, reviewer, reason, Number(changed), new Date().toISOString());
    if (next === "sent") outbox(draft, body);
    db.prepare("UPDATE mail SET state=? WHERE id=?").run(next, id);

    if (next === "sent" && changed && draft.risk === "low") {
      const shorter = body.trim().length < Math.min(draft.reply.length * 0.85, 220);
      if (shorter && style().style !== "concise") {
        const newStyle = db.prepare("INSERT INTO styles(style,created_at) VALUES ('concise',?)")
          .run(new Date().toISOString()).lastInsertRowid;
        db.prepare("UPDATE settings SET v=? WHERE k='style'").run(String(newStyle));
        db.exec("UPDATE autonomy SET streak=0");
      }
    }
    return get(id)!;
  });
}

export function rollback(id: number): object {
  return transaction(() => {
    if (!db.prepare("SELECT id FROM styles WHERE id=?").get(id)) throw new InboxError(404, "Style version not found.");
    db.prepare("UPDATE settings SET v=? WHERE k='style'").run(String(id));
    db.exec("UPDATE autonomy SET streak=0");
    return style();
  });
}

export function snapshot(): object {
  return {
    mail: (db.prepare("SELECT * FROM mail ORDER BY created_at DESC LIMIT 150").all() as Row[]).map(decode),
    streaks: db.prepare("SELECT * FROM autonomy WHERE streak > 0 ORDER BY topic").all(),
    style: style(), styles: db.prepare("SELECT * FROM styles ORDER BY id").all(),
    audit: db.prepare("SELECT * FROM review ORDER BY id DESC LIMIT 100").all(),
    outbox: db.prepare("SELECT * FROM outbox ORDER BY created_at DESC LIMIT 100").all(),
    autoSend: process.env.INBOX_AUTO_SEND === "1",
  };
}

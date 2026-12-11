/** Inbox API plus same-origin console and two allowlisted service proxies. */
import { createServer } from "node:http";
import type { IncomingMessage, ServerResponse } from "node:http";
import { readFileSync } from "node:fs";
import { randomUUID } from "node:crypto";
import { basename } from "node:path";
import { fileURLToPath } from "node:url";
import { generateDraft, providerMode } from "./agent.ts";
import type { Email } from "./agent.ts";
import { dataDir, existing, get, InboxError, review, rollback, save, snapshot, style } from "./storage.ts";
import type { Review } from "./storage.ts";

const port = Number(process.env.UI_PORT ?? "8000");
const origin = `http://127.0.0.1:${port}`;
const assetRoot = new URL("../operator_ui/", import.meta.url);
const staticFiles: Record<string, [string, string]> = {
  "/": ["index.html", "text/html; charset=utf-8"],
  "/styles.css": ["styles.css", "text/css; charset=utf-8"],
  "/console.js": ["console.js", "application/javascript; charset=utf-8"],
};
const reviews = ["send", "edit_send", "replace_send", "reject", "escalate"] as const;

function field(body: Record<string, unknown>, name: string, max: number): string {
  const value = body[name];
  if (typeof value !== "string" || !value.trim() || value.length > max) {
    throw new InboxError(400, `${name} must contain 1 to ${max} characters.`);
  }
  return value.trim();
}

async function payload(req: IncomingMessage): Promise<Record<string, unknown>> {
  if (req.headers["content-type"]?.split(";")[0] !== "application/json") throw new InboxError(415, "Use application/json.");
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const data of req) {
    const chunk = Buffer.isBuffer(data) ? data : Buffer.from(data);
    size += chunk.length;
    if (size > 2_000_000) throw new InboxError(413, "Request body is too large.");
    chunks.push(chunk);
  }
  try {
    const value: unknown = JSON.parse(Buffer.concat(chunks).toString("utf8"));
    if (typeof value === "object" && value !== null && !Array.isArray(value)) {
      return value as Record<string, unknown>;
    }
  } catch {
    // Both parse errors and non-object payloads get a friendly input error.
  }
  throw new InboxError(400, "Request body must be a JSON object.");
}

function reply(res: ServerResponse, status: number, data: unknown): void {
  res.writeHead(status, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"});
  res.end(JSON.stringify(data));
}

async function forward(target: string, path: string, method: string, body: object | undefined, res: ServerResponse): Promise<void> {
  if (!/^\/v1\/[a-z0-9/-]+$/.test(path)) throw new InboxError(404, "Unknown service route.");
  const portKey = target === "knowledge" ? "KNOWLEDGE_PORT" : "SCOPE_PORT";
  const fallback = target === "knowledge" ? "8001" : "8003";
  const response = await fetch(`http://127.0.0.1:${process.env[portKey] ?? fallback}${path}`, {
    method, headers: {"Content-Type": "application/json"},
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(target === "scope" ? 220_000 : 65_000),
  }).catch(() => { throw new InboxError(503, `${target} service is unavailable.`); });
  reply(res, response.status, await response.json());
}

const server = createServer(async (req, res) => {
  try {
    const method = req.method ?? "GET";
    const rawPath = req.url?.split("?")[0] ?? "/";
    if (req.headers.origin && req.headers.origin !== origin) throw new InboxError(403, "Origin is unavailable.");
    if (req.headers.host && req.headers.host !== `127.0.0.1:${port}` && req.headers.host !== `localhost:${port}`) {
      throw new InboxError(403, "Use the local console address.");
    }
    res.setHeader("X-Content-Type-Options", "nosniff");
    res.setHeader("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'");
    const asset = staticFiles[rawPath];
    if (method === "GET" && Object.hasOwn(staticFiles, rawPath) && asset) {
      res.writeHead(200, {"Content-Type": asset[1]});
      res.end(readFileSync(fileURLToPath(new URL(basename(asset[0]), assetRoot))));
      return;
    }
    if (method === "GET" && rawPath === "/health") {
      reply(res, 200, {status: "ok", mode: providerMode});
      return;
    }
    if (method !== "GET" && method !== "POST") throw new InboxError(405, "Use GET or POST.");
    const body = method === "POST" ? await payload(req) : undefined;
    const proxy = rawPath.match(/^\/api\/(knowledge|scope)(\/.*)$/);
    if (proxy) {
      await forward(proxy[1], proxy[2], method, body, res);
      return;
    }
    if (method === "GET" && rawPath === "/api/inbox") {
      reply(res, 200, snapshot());
      return;
    }
    if (method === "GET" && rawPath === "/api/inbox/examples") {
      const fixture = readFileSync(new URL("emails.json", import.meta.url), "utf8");
      reply(res, 200, JSON.parse(fixture));
      return;
    }
    if (body && rawPath === "/api/inbox/draft") {
      const email: Email = {
        id: body.id === undefined ? randomUUID() : field(body, "id", 120),
        from: field(body, "from", 160), subject: field(body, "subject", 240), body: field(body, "body", 12_000),
      };
      if (!/^[^\s@<>]+@[^\s@<>]+\.[a-z]{2,}$/i.test(email.from)) throw new InboxError(400, "Enter a valid email address.");
      if (!/^[A-Za-z0-9_.-]+$/.test(email.id)) throw new InboxError(400, "Email ID contains unsupported characters.");
      const found = existing(email);
      const profile = style();
      reply(res, 200, found ?? save(await generateDraft(email, profile.style, profile.id, dataDir)));
      return;
    }
    if (body && rawPath === "/api/inbox/review") {
      const action = field(body, "action", 30) as Review;
      if (!reviews.includes(action)) throw new InboxError(400, "Unknown review action.");
      const final = body.reply === undefined ? undefined : field(body, "reply", 6000);
      const reason = body.reason === undefined || body.reason === "" ? "" : field(body, "reason", 250);
      reply(res, 200, review(field(body, "id", 120), action, field(body, "reviewer", 100), final, reason));
      return;
    }
    if (body && rawPath === "/api/inbox/rollback") {
      if (!Number.isInteger(body.version) || Number(body.version) < 1) throw new InboxError(400, "Invalid style version.");
      reply(res, 200, rollback(Number(body.version)));
      return;
    }
    const id = rawPath.match(/^\/api\/inbox\/([A-Za-z0-9_.-]+)$/)?.[1];
    if (method === "GET" && id) {
      const item = get(id);
      if (item) {
        reply(res, 200, item);
        return;
      }
    }
    throw new InboxError(404, "Route or record not found.");
  } catch (error: unknown) {
    if (error instanceof InboxError) reply(res, error.status, {error: error.message});
    else {
      console.error("Inbox service error", error instanceof Error ? error.name : "unknown");
      reply(res, 500, {error: "Inbox could not finish this operation."});
    }
  }
});

server.listen(port, "127.0.0.1", () => console.log(`Inbox and console on ${origin}`));

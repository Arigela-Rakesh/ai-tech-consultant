# Design

## One product knowledge service

A support team loses time when each person has to find the same product settings from scratch. An engineer loses time when a request for a simple configuration change is estimated as custom development. A client loses time when a verbal request becomes a proposal without a shared definition of what changed.

This system puts the product facts in one service. Support staff can see what the source says before choosing what to send. A consultant can see which features have a documented setting and which need discovery. Human reviewers retain responsibility for commercial or account decisions.

The assignment brief defines the three tasks and submission requirements. The preparation guide informed the ingest-first implementation order, approved-baseline comparison, and failure scenarios. [Business Labs preparation guide](https://dour-blade-da4.notion.site/Business-Labs-Assignment-Prep-Ref-Material-3fa573730b5a80dba8acc02ececd982c)

## How the services connect

```mermaid
flowchart LR
    Operator --> Console[Local web console]
    Console --> Brain[Python Knowledge API]
    Console --> Inbox[TypeScript Inbox Agent]
    Console --> Scope[Python Meeting to Scope]
    Help[Public sitemap and help articles] --> Brain
    Inbox -->|POST /v1/query| Brain
    Scope -->|POST /v1/query| Brain
    Brain --> KB[(SQLite articles, FTS5, expert queue)]
    Inbox --> IB[(SQLite drafts, reviews, simulated outbox)]
    Scope --> SC[(SQLite transcripts, revisions, approvals)]
```

The Node service serves the console and forwards the two Python APIs. Both downstream tools consume the same answer contract. Each task owns its database. A one-command launcher starts the processes and stops them together. It binds to loopback. The app assumes one trusted operator, so browser reviewer names are audit labels. A deployment with multiple users would need authentication, role permissions, and isolation.

## Knowledge Brain

Because the public help center changes, the crawler uses the sitemap as the revision manifest. On every article it records the revision, processing state, date, and HTTP validators. Its default is one request per second. It checks the applicable robots rules, bounds downloads, retries temporary failures, and checkpoints each page. A fresh run resumes at the next pending or failed revision. An operating-system lock keeps the CLI and app from crawling the same local database concurrently.

A successful sitemap snapshot lets the crawler remove articles that disappeared. The crawler keeps the previous index if the sitemap is invalid or unexpectedly shrinks by more than 20%. An article returning 404 or 410 is removed, including its indexed chunks. If its layout fails to parse, the previous version stays and the manifest records a failure. For missing sitemap revision markers, ETag or Last-Modified may avoid a full fetch.

The parser keeps article headings, section text, breadcrumbs, and screenshot links with nearby context. Each chunk is about 200 words with a 25-word overlap. Search uses SQLite FTS5, weighted fields, word normalization, and term coverage. This is a lexical retrieval implementation. It runs on the local machine and does not require a vector service. Synonyms and word order can still affect which evidence appears first.

Screenshot alt text is searchable immediately. If a vision provider is configured, a bounded batch adds descriptions and marks which images were described. The source URL remains attached. A description is evidence for review, and an unclear screenshot can still be opened by an operator.

The query service retrieves candidate snippets, then either uses the configured model to answer with sources or quotes supported material in deterministic mode. Claude and Ollama get source IDs and text in a structured request. The API rejects citation IDs outside the supplied set. Missing evidence creates an expert task on the chat path. Publishing an answer records its reviewer and version. Expert notes are retrieved for closely matching questions only, since one customer’s exception may not generalize.

## Inbox Agent

The inbox exists to reduce writing time while preserving reviewer control. It classifies the message using ordered intent rules. The rules give account security, refunds, cancellations, and complaints priority. The draft includes category, risk, sources, next action, mode, and prompt version. The email text is data. Security emails bypass model drafting. Other high-risk drafts remain generic before human review.

A reviewer can send unchanged, edit, replace, reject, or escalate a draft. In a single SQLite transaction the service records the action, writes the outbox if applicable, updates the message state, and learns from the event. The incoming message ID and unique outbox key guard against duplicate delivery after a retry. The outbox is a simulation and keeps the sent text for comparison.

“Same kind” is one eligible topic such as changing the website name. The rule also checks the prompt and style versions. “Unchanged” preserves wording after normalizing line endings and trimming outer whitespace. Twenty successive human sends in that topic qualify it for a local auto-send trial if the feature is enabled. Each auto-send also needs low risk, the expected article, and an exact canonical reply. A rejection, correction, failed review, or flagged automated result clears the streak. Other categories cannot inherit it.

The first substantial shortening of a low-risk reply creates a concise style version. Future drafts use that style and previous versions remain restorable. The change affects phrasing. The tool keeps product facts in the Brain and does not reuse raw customer-specific reply text as training data. A wider team rollout would need more evidence before automatically promoting a new style.

## Meeting to Scope

A meeting mixes requests, questions and suggestions. The transcript analyst processes manageable segments, deduplicates findings, and attaches supporting line numbers. The feasibility role calls the Knowledge Brain for each requirement. It labels an item documented configuration, partial coverage, discovery, or a custom-development candidate. Missing product evidence leads to discovery.

The scope planner assigns stable IDs and acceptance checks. The estimator adds low and high ranges from explicit task rules and keeps extra quote effort outside baseline totals. The proposal renderer uses those same scope records and totals, so an unverified feature does not become an implementation promise. The plan holds open questions, assumptions and dependencies for human review.

A follow-up starts with the latest approved scope and preserves its existing IDs. Explicit changes can replace or remove items. New deliverables go into a separate quote, and a changed labeled constraint records the previous value. Ambiguous matches are review questions. Draft scope versions never become the baseline until an operator approves them. The export API enforces approval of the exact version requested. It creates a local Markdown artifact for the operator.

## Model routing and tradeoffs

Claude is the default provider. The proposed baseline uses Haiku 4.5 for short grounding and drafts, and Sonnet 4.6 for transcript extraction or longer questions. Model IDs are configurable. They are candidates pending measured Claude comparisons. Both providers use structured output and the app validates key fields. The runtime records token counts and durations without logging prompts to the model usage file. [Claude structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)

The local Ollama option supports Llama 3.2 3B, Qwen 2.5 1.5B and an optional Moondream 1.8B vision stage. In Ollama mode, the inbox and scope tool use extractive evidence from the Knowledge Brain, which avoids a second text model call for routine lookups. Scope analysis preserves explicit transcript requests when a model output shortens them. Deterministic mode offers an offline baseline using product excerpts, rules, and explicit transcript cues. It still runs the full review and scope-versioning workflow. [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs)

A hosted deployment, real email delivery, account-specific case lookup, and multi-tenant permissions are outside this build. The first deployment would benefit from real review examples, source citations validated claim by claim, explicit quote approval, and a retrieval comparison with semantic embeddings. The fixture meetings are scripted, so recordings from consenting participants and human-reviewed estimate references still matter.

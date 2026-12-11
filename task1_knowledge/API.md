# Knowledge Brain HTTP API

Base URL on a default local launch is `http://127.0.0.1:8001`. The console also forwards these paths under `/api/knowledge`. The service binds to loopback.

```powershell
Invoke-RestMethod -Uri http://127.0.0.1:8001/v1/query -Method Post -ContentType 'application/json' -Body '{"question":"Where can I change the website name?","client":"evaluation","create_task":false}'
```

## `POST /v1/query`

| Field | Type | Meaning |
|---|---|---|
| `question` | string | Required, at most 2,500 characters |
| `client` | string | Optional. One of `chat`, `inbox`, `scope`, `evaluation`. Defaults to `chat` |
| `create_task` | boolean | Optional. Defaults to true for `chat` and false otherwise |

The response contains `status` (`answered`, `insufficient_evidence` or `unavailable`), `answer`, `sources`, `needs_human`, nullable integer `task_id`, `mode` and `client`. Unsupported questions return HTTP 200 with an empty source list so the caller can handle abstention as a workflow outcome. Use HTTP status separately for input or network errors.

Sources include `id`, canonical `url`, `title`, `section`, supporting `excerpt`, `origin` and `images`. Image entries contain an HTTPS URL, alt text, description and processing status. `coverage` measures lexical term overlap.

| Route | Result |
|---|---|
| `GET /health` | Local service health and selected provider |
| `GET /v1/ingestion` | Article counts by origin, image states, and crawl checkpoint report |
| `POST /v1/ingestion` | Body `{}`. Requests a background crawl |
| `GET /v1/tasks` | Recent expert questions and their state |
| `POST /v1/tasks/{id}/resolve` | Publish a reviewed record with `answer`, `expert` and optional HTTPS `source_url` |
| `GET /v1/expert-answers/{id}` | Most recent approved answer for an expert task |

Send JSON for POST requests. HTTP 400 indicates invalid fields, 404 a missing record or route, 413 an oversized body, 415 an unsupported content type, and 500 an unexpected local error. Errors contain an `error` string. Provide a timeout for the remote provider path and handle missing evidence or service downtime before making a recommendation.

# Business Labs AI Tech Consultant

One local console for product questions, support email replies, and project proposals. The TypeScript Inbox Agent and Python Meeting to Scope service both call the Python Knowledge Brain over HTTP.

## Start the app

Install Python 3.12+ and Node.js 24+. Run from this folder.

```powershell
python run.py --ollama
```

Open [the console](http://127.0.0.1:8000). This workspace selects `qwen2.5:1.5b` in its local `.env`. A clean clone uses `llama3.2:3b` in Ollama mode unless `OLLAMA_MODEL` selects another installed model. For a deterministic demo, run `python run.py --offline`. For Claude, set `AI_PROVIDER=claude` and `ANTHROPIC_API_KEY` in `.env`, then run `python run.py`.

1. **Knowledge Brain** — Ask about a Brilliant Directories setting, open its source, or publish a reviewed answer from the expert queue.
2. **Inbox Agent** — Load a sample email, generate a draft, and record a review. Sends go to a local outbox.
3. **Meeting to Scope** — Load Harbor Local discovery, build and approve the baseline, then load the Harbor Local follow-up. Compare the changes and download the approved proposal.

## Refresh and verify

```powershell
python run.py --ollama --crawl
python evaluation/run.py
python evaluation/run.py --ollama llama3.2:3b
npm.cmd --prefix task2_inbox ci
npm.cmd --prefix task2_inbox run typecheck
```

The app boots with 15 cited quick references on a clean clone. The first crawl runs in the background and checkpoints each article. It checks again every 24 hours while running. For local vision, install `moondream:1.8b`, set `OLLAMA_VISION_MODEL=moondream:1.8b`, and start with `--crawl`. Process a selected batch with `python run.py --ollama --vision-only 5`.

[Design](DESIGN.md) · [Evaluation](EVALS.md) · [Knowledge API](task1_knowledge/API.md) · [Demo walkthrough](DEMO.md)

This is a single-operator local app. The example emails and transcripts are synthetic. Runtime databases and credentials are ignored by Git.

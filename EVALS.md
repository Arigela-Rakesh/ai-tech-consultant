# Evaluation

## Method

I ran the local services end to end on Windows with Python and Node. The evaluation runner starts each configuration with a new SQLite directory and the same cited seed. It records the expected outcome, the observed outcome or failure, wall-clock latency, provider calls and token-based inference cost. The measurements include HTTP and local processing. They exclude installation and the initial crawl.

The 117 deterministic cases cover 30 knowledge checks, 59 inbox checks and 28 scope checks. These are authored rubric checks. A passing case meets its listed assertions. General accuracy on unseen customer data and the engineering estimate ranges still need feedback from human reviewers.

## Deterministic full run

| Task | Passed / run | Median | p95 | Model spend |
|---|---:|---:|---:|---:|
| Knowledge Brain | 30 / 30 | 13 ms | 310 ms | US$0 |
| Inbox Agent | 59 / 59 | 14 ms | 37 ms | US$0 |
| Meeting to Scope | 28 / 28 | 31 ms | 92 ms | US$0 |

- **Knowledge** checks known answers, article IDs, visible screenshot evidence, five unsupported or manipulated questions, deduplicated escalation, and a synthetic article that is updated and removed. The screenshot-only toggle in the replacement test exercises indexing of an image description. Model vision is measured separately.
- **Inbox** checks 56 written emails against expected intent and review behavior. The workflow checks prove the 20-approval threshold, single outbox write on retry, topic isolation, revocation after a flagged auto-send, a shorter style after feedback, and rollback.
- **Scope** checks setting detection, unknown requests, open questions, long-segment extraction, duplicate collapse, input instructions, and changes against the approved baseline. A workflow test blocks stale approval and export before approval. Estimates are checked for valid and consistent totals. No actual engineering times were available as a reference.

First-run failures included an account-specific cancellation that picked up unrelated evidence and two scope lookups that missed documented settings. The fixes tightened cancellation abstention and focused the capability query. The next run exposed a Stripe regression, and a focused Stripe query then retrieved the expected fact. A DOM integration check exercised the console's cited answer, simulated outbox, approval, and follow-up controls.

## Local model comparison

The first comparison used the same six fixed cases per task for both Ollama models. Each task includes cases that may return a rule-based result without a provider call. The `provider_calls` column in the JSON records distinguishes those paths. Both model runs used the local CPU and had US$0 in API charges. Electricity and hardware costs were outside the measurement.

| Task | Llama 3.2 3B | Llama median | Qwen 2.5 1.5B | Qwen median |
|---|---:|---:|---:|---:|
| Knowledge Brain | 6 / 6 | 12.41 s | 5 / 6 | 5.89 s |
| Inbox Agent | 6 / 6 | 10.95 s | 3 / 6 | 2.28 s |
| Meeting to Scope | 4 / 6 | 8.61 s | 2 / 6 | 3.71 s |

The smaller model missed a named navigation step, generated replies as short as 17 characters, and sometimes replaced a full requested deliverable with a fragment. Llama was stronger in the first quality sample. The changes after that comparison reject unusually short drafts, narrow the question for known how-to topics, and preserve literal transcript requirements when a model shortens them. The first results are preserved so these failures remain visible.

On the revised pipeline, Qwen passed 17 of 18 cases. The task-level results were 5/6 for knowledge at a 4.48 s median, 6/6 for inbox at a 2.13 s median and 6/6 for scope at a 3.35 s median. Its CSV import answer still omitted the verified **List Actions** step. This workspace uses Qwen for its measured latency and leaves the full Claude benchmark pending. [Revised Qwen results](evaluation/results-qwen-verified-quick.json)

The public crawl read a sitemap of 1,560 article URLs and indexed 1,559 after one retry. One sitemap URL returned a permanent missing response. The retry fetched one repaired training article and skipped the 1,559 recorded revisions. The complete index stays in the ignored runtime folder.

A smoke check on the full index initially confused a website's display name with its domain. The correction gives an exact, named setting in a source excerpt more weight than scattered word matches in other articles. The regression case adds a domain-management distractor to the seed index and verifies the General Settings citation. A second check rejects a one-letter model answer and verifies that the user receives a sourced excerpt.

Moondream returned stored descriptions for two of three public Search Settings screenshots. One attempt failed. One caption described part of the settings navigation correctly but mislabeled the page as Google Search. The index now prefers the original article's alt text when available. The remaining 6,235 images have source references and are queued for optional captioning.

## Claude configuration

Claude is the default provider. Haiku 4.5 and Sonnet 4.6 are configured. Live Claude validation is pending an API key with credits. The intended comparison runs both models with the same inputs, schema and pass criteria. Current standard input/output prices are US$1/US$5 per million tokens for Haiku 4.5 and US$3/US$15 for Sonnet 4.6. These rates are inputs to cost calculations. [Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing)

```powershell
python evaluation/run.py
python evaluation/run.py --ollama qwen2.5:1.5b --quick
python evaluation/run.py --ollama llama3.2:3b --quick
python evaluation/run.py --model claude-haiku-4-5-20251001 --out evaluation/results-haiku.json
python evaluation/run.py --model claude-sonnet-4-6 --out evaluation/results-sonnet.json
```

Omit `--quick` for the complete case suite with either installed Ollama model. [Deterministic results](evaluation/results-offline.json) · [First Qwen run](evaluation/results-qwen-quick.json) · [First Llama run](evaluation/results-llama-quick.json).

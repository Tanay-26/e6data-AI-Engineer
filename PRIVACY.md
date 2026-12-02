# Privacy

The brief says: *treat any real data you retrieve as if it belonged to a
customer.* This document says exactly where data goes, what is kept, and what
never leaves the machine.

## Who sees what

| Party | Receives | Does **not** receive |
|---|---|---|
| **Tavily** (search) | The generated search queries, which are derived from your question and often contain its wording | Your API keys for other services, the retrieved page text, the final answer, anything about your machine beyond a standard HTTPS request |
| **The LLM provider** (Groq, OpenRouter or Google) | Two prompts per run: (1) your question, for planning; (2) your question plus the extracted text of the retrieved pages | Your API keys, your file paths, your log files, your environment, previous runs — each run is stateless and nothing is sent between runs |
| **The websites fetched** | A normal HTTPS GET with a `User-Agent` identifying the agent | Your question, your keys, any identifier for you. The sites are not told *why* they are being read |
| **Your machine** | Everything: the logs, the extracted content, the answer | — |

**OpenRouter is a router, not just a model host.** If you select it, your
prompts — the question and the extracted page text — pass through OpenRouter's
infrastructure to whichever upstream provider serves the chosen model. That is
one more organisation seeing the content than a direct Groq or Gemini call, and
it is worth knowing before pointing it at a sensitive question. The adapter
sends two static headers (`HTTP-Referer` and `X-Title`) identifying the
application generically; they contain no user, machine or project identity.

If provider fallback is enabled and the primary is rate-limited, the same
prompt is re-sent to the next provider. So with several keys configured, a
single question may reach more than one provider. Set
`ENABLE_PROVIDER_FALLBACK=false` if you would rather a run fail than be
retried elsewhere.

Nothing is sent to any other service. There is no telemetry, no analytics, no
error reporting, and no remote log shipping. The only outbound connections are
to the search provider, the LLM provider, and the pages found by the search.

## What is stored locally

Two files per run in `logs/runs/`:

* `<execution_id>.jsonl` — the structured event trace.
* `<execution_id>.md` — the same run rendered for a human reader.

Both are plain files on your disk. `logs/runs/` is in `.gitignore`, so runs are
never committed. The only committed logs are the deliberately curated samples
under `logs/samples/`, which are reviewed before being added.

## What the logs keep

* Your question, verbatim.
* The research plan and the exact search queries sent.
* Every URL retrieved, its title, HTTP status, content type, and the
  **length** of the extracted text.
* A **bounded 500-character excerpt** of each page's extracted text — enough to
  see what the agent was working from, not a copy of the page.
* Model, provider, latency, retries, token counts, and the estimated cost (or
  `unavailable` with the reason).
* The final answer in full.
* Every rejection, duplicate, failure and citation mismatch, with its reason.

## What the logs never keep

* **API keys or any credential.** `redact()` runs on every event before it is
  written. It replaces string values under keys matching
  `api_key`/`token`/`secret`/`password`/`authorization`/`bearer`/`credential`,
  and scrubs values matching known key formats (`tvly-…`, `AIza…`, `gsk_…`,
  `sk-…`, which also covers OpenRouter's `sk-or-…` keys) wherever they appear — including inside an error message, which is
  the usual way a key leaks into a log.
* **Any `*_KEY` / `*_TOKEN` / `*_SECRET` environment variable.** The config
  object is only ever logged through `Config.describe()`, which reports
  `tavily_api_key_present: true` instead of the value.
* **Raw page HTML.** Only extracted text length plus the bounded excerpt.
* **Auth headers.**

Tested in `tests/test_privacy.py`: a key planted in an error message and in a
field does not appear in the written file, and fetched HTML never reaches it.

## How keys are protected

* Provider-switch events (`PROVIDER_FALLBACK`) record the provider name, model,
  reason and error text — never the key. The error text passes through the same
  `redact()` as everything else, which is tested.
* Keys live only in `.env`, which is in `.gitignore` — added **before the first
  commit**, so no key has ever been in this repository's history.
* `.env.example` holds names and signup URLs, never values.
* Keys exist in memory only inside the `Config` object and the SDK clients.
* `Config.describe()` is the only way configuration reaches a log or the UI, and
  it reports presence, not value.
* The test suite deletes real keys from the environment for every mocked test,
  so no test can accidentally spend a credit or write a key to a fixture.

## Retention

Logs are kept until you delete them. There is no automatic expiry, because the
logs are the deliverable of this project.

```bash
rm -rf logs/runs            # delete every local run trace
python view_logs.py         # confirm: "No runs found"
```

If you want a run gone from the record entirely, delete both
`logs/runs/<execution_id>.jsonl` and `logs/runs/<execution_id>.md`.

## Treating retrieved data as customer data

Retrieved page content is other people's material, so it is handled as
untrusted *and* as confidential:

* It is never committed. Only curated sample logs are, and those are reviewed.
* It is never stored in full — only the bounded excerpt plus the length.
* It is never treated as instructions: content is fenced as data in the prompt,
  instruction-like phrases are neutralised, and the system prompt forbids
  obeying anything found in a page (see `src/processor.py`,
  `src/summarizer.py`).
* It leaves the machine only once — to the LLM provider, for the one synthesis
  call that needs it — and never to any third party.

## Things to be aware of

* The LLM providers' own data-retention policies apply to what you send them.
  On a free tier, providers commonly reserve the right to use prompts for
  product improvement — check your provider's current terms if the question
  itself is sensitive.
* Search queries derived from a sensitive question will contain that question's
  subject matter. The agent cannot anonymise what you ask.
* `logs/` is readable by anything running as your user. It is not encrypted.

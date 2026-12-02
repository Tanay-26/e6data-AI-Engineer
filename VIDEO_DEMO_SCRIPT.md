# Video script — one take, both branches, ~3:00

**Hard limit 4:00. Target 3:00.** Word-for-word narration below; read at a
normal pace (~150 wpm). Every line has the exact action beside it.

**Read this once before recording. Then do the setup checklist. Then record.**

---

## PART 1 — Pre-recording setup (do this first, ~10 minutes)

### 1.1 Check the agent can actually run

Start on the Phase 2 branch — `check_ready.py` lives there.

```bash
cd /Users/tanaykotia/Desktop/e6data-ai-agent
source .venv/bin/activate
git checkout phase-2-improvements
python check_ready.py
```

You need **four ✔ lines**. If the LLM line says the quota is exhausted, it will
tell you how long to wait. **Do not start recording until all four are ✔** — the
free tier has a daily token budget and a run costs 4,000–7,000 tokens.

> If you are short on quota: open `.env`, set `MAX_SOURCES_TOTAL=5` and
> `MAX_CONTENT_TOKENS=2500`. Runs then cost roughly half. Change it back after.

### 1.2 Tidy the log index, then pre-run one query

Earlier experiments left failed runs in the index. Clear the scratch logs so the
index you show on camera is clean (the committed evidence in `logs/samples/` is
untouched):

```bash
rm -f logs/runs/*.jsonl logs/runs/*.md
git checkout main
streamlit run app.py
```

> **Why not `rm -rf logs/runs`?** That removes the directory itself, and an
> earlier version of this checklist did exactly that. It only ever clears
> scratch runs — the committed evidence lives in `logs/samples/` and is safe
> either way — but deleting the directory means the next run has to recreate
> it, and it is one slip away from taking `logs/samples/` with it. The command
> above clears the same scratch files without removing anything else.

In the browser, click the **Kafka vs RabbitMQ** example chip and press
**🔎 Research**. Let it finish. **Leave that completed result on screen.**

This is the result you will show in Segment 2. The brief allows this; you will
say so honestly on camera (the script does it for you in one short line).

### 1.3 Note the execution ID

In the finished result, open **Execution details** and copy the execution ID
(looks like `run_20261202_143022_a1b2c3d4`). Write it on paper — you will type
it in Segment 3.

### 1.4 Open these, in this order, and leave them open

| # | What | State it should be in |
|---|---|---|
| 1 | **Browser tab** — `localhost:8501` | Showing the finished Kafka result, on branch `main` |
| 2 | **Terminal window A** (large font) | In the project dir, venv active, `streamlit run app.py` running — do not touch it |
| 3 | **Terminal window B** (large font) | In the project dir, venv active, empty prompt — this is the one you type in |

### 1.5 Make everything legible

- **Terminal font:** Terminal → Settings → Profiles → Font → **18pt or larger**.
- **Browser zoom:** `⌘ +` twice (about 125%).
- **Screen resolution:** record at **1080p**. If your display is larger, that's
  fine — the recorder scales it.

### 1.6 Hide anything private

- Close Slack, email, and any tab that is not `localhost:8501`.
- **Hide your bookmarks bar:** Safari → View → Hide Favourites Bar
  (Chrome: `⌘ ⇧ B`).
- **Never open `.env` on camera.** Your API keys are in it.
- Terminal window B: run `clear` so no earlier output is visible.

### 1.7 Microphone

- Use your laptop mic in a quiet room — fine for this.
- Record **10 seconds of yourself talking** and play it back. Check you are not
  too quiet and there is no echo. Do this *before* the real take.
- Sit about an arm's length from the laptop. Don't lean in and out.

### 1.8 Screen recording

**QuickTime (simplest, already on your Mac):**
1. Open QuickTime Player → File → **New Screen Recording**.
2. Click the **Options** menu → under *Microphone*, select **MacBook
   Microphone**. (If you skip this you record silence — the single most common
   mistake.)
3. Choose **Record Entire Screen**. Click **Record**.
4. To stop: click the **⏹ stop button in the menu bar**, then ⌘S to save.

**OBS (if you prefer):** Sources → **+** → *Display Capture*; Sources → **+** →
*Audio Input Capture* → MacBook Microphone. Settings → Output → Recording
Quality **High**, Format **MP4**. Then **Start Recording**.

---

## PART 2 — The script

> **Bold = what you do.** Plain text in quotes = what you say, word for word.

### 0:00–0:20 — Intro

**Do:** Start on the browser tab showing the finished Kafka result.

> "This is a web research agent. The outcome I set before writing any code was:
> given a research question, retrieve information from multiple live web
> sources and produce a structured, evidence-grounded summary with clickable
> source references, while recording a complete, human-readable execution
> trace.
>
> I built it in two phases, on two branches. I'll show Phase 1, then switch
> branches and show what the logs made me fix."

### 0:20–1:10 — Phase 1 working (on `main`)

**Do:** Scroll slowly from the top of the result to the bottom.

> "This result is from a run I did a minute ago, so we're not watching a
> loading spinner — the stages you'd see are planning, searching, fetching,
> analysing, summarising and verifying.
>
> The answer has a fixed structure: executive summary, key findings, detailed
> explanation, conflicting information and limitations, conclusion. Every
> factual claim carries a numbered citation."

**Do:** Scroll to the **Sources** section at the bottom of the answer.

> "And the sources are real, clickable links — generated from the retrieval
> record, not from the model. The model never writes this list."

**Do:** Click to expand **Sources**.

> "Each source shows whether the full page was read or whether we fell back to
> the search snippet because the site blocked us, plus its relevance score."

**Do:** Click to expand **Execution details**.

> "And here's the cost of the run: total duration, time per stage, token
> counts. Cost says 'unavailable' because I couldn't verify a published price
> for this model — I'd rather print that than invent a number."

### 1:10–1:45 — The logs

**Do:** Switch to **Terminal window B**. Type:

```bash
python view_logs.py
```

> "Every run writes a log. Here's the index — the question, status, duration,
> sources and tokens."

**Do:** Type (paste the execution ID you wrote down):

```bash
python view_logs.py run_2026...
```

**Do:** Scroll slowly through the report.

> "And this is the run itself. Numbered steps, the plan the model produced, every
> search with its query and the URLs it returned, every page fetch with its
> status, both model calls with their tokens and latency, and the citation
> check.
>
> Each step says in plain English why it happened. That was the requirement I
> cared about most — a stranger should be able to read this without opening the
> source code."

### 1:45–2:25 — The bug (switch to `phase-2-improvements`)

**Do:** In Terminal B, type:

```bash
git checkout phase-2-improvements
```

> "For Phase 2 I ran twenty-five varied questions and read the logs. I found a
> bug I'd never have seen from the UI, because it fixed itself."

**Do:** Type this (the before-logs are committed, so nothing re-runs):

```bash
python view_logs.py --runs-dir logs/samples/phase1_bug_evidence run_20261202_090102_8c9553b7
```

**Do:** Scroll to steps 3–6. They fit on one screen.

> "Here's the preserved before-log. Step 3 starts the first model call. Step 4,
> eight milliseconds later, it fails with 'Connection error' and retries. Step
> 6, the successful call, takes nearly two seconds — so that failure never left
> my machine.
>
> It happened in twenty-four of twenty-five runs. Never the first run of a
> process, exactly once in every run after. That pattern isn't a flaky network.
>
> The cause: each run creates a new asyncio event loop, but the agent was
> caching one HTTP client whose connection pool held sockets belonging to the
> loop that had already closed."

**Do:** Type:

```bash
pytest tests/test_event_loop_reuse.py -q
```

> "The fix caches clients per event loop. And this regression test fails on the
> Phase 1 tag and passes here — I checked both, because a regression test that
> passes on the broken code proves nothing."

### 2:25–2:50 — The feature

> "The logs also chose the feature. Every one of the six failures across those
> twenty-five runs was a provider token limit — and twenty-four of twenty-five
> runs were sitting within four percent of the content cap. It wasn't a limit I
> occasionally approached; it was a target I hit every time."

**Do:** Type:

```bash
python -c "from src.config import Config; c=Config.load(); print('effective content budget:', c.effective_content_budget)"
```

> "So the budget now derives from the provider's real ceiling instead of a
> number I picked — four thousand eight hundred, below the four thousand nine
> hundred and ninety-eight that failed. And if the provider still rejects the
> request, the agent shortens the content and retries instead of throwing the
> whole run away.
>
> The question that failed with a four-one-three now completes, with six
> sources and zero citation warnings.
>
> The interesting part is the feature I didn't build. I assumed I'd add search
> caching — but across a hundred and twenty-three searches there were a hundred
> and twenty-three distinct queries and zero repeats. A cache would have scored
> nothing. The logs overruled me."

### 2:50–3:00 — Close

> "So: an agent that reaches a stated outcome and logs every step, a bug the
> logs exposed and the UI hid, and a feature the data chose over my instinct.
> Everything I couldn't verify — including one path that's only covered by
> tests — is written down in the docs. Thank you."

**Do:** Stop the recording.

---

## PART 3 — After recording

1. **Watch it back with sound.** Check: audio present, text legible, no `.env`
   on screen, under 4:00.
2. If a segment went badly, re-record **only** that segment and join them — or
   just do another full take; it's three minutes.
3. Export as **MP4, 1080p**.
4. Upload to Google Drive with the Google Doc. Set the folder to
   **"Anyone with the link – Viewer"**.

## Troubleshooting on the day

| Problem | Fix |
|---|---|
| Research button greyed out | `.env` is missing a key — run `python check_ready.py` |
| Run fails with a rate limit | Daily free-tier budget. `check_ready.py` says how long to wait. Use your pre-run result and say so |
| Streamlit shows "Can't connect" | The app isn't running. In Terminal A: `streamlit run app.py` |
| `git checkout` refuses | Uncommitted changes — `git status`, then `git stash` |
| You fluff a line | Pause, breathe, say it again. Cut the stumble afterwards, or leave it — they're assessing engineering, not presenting |

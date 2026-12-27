# 5-Minute Live Demo

Audience: hackathon judges / on-call reviewer. Goal: show the agent diagnose a real
injected fault on the **simulated** platform, stop at the human gate, record an approve
and a send-back, recognise a false alarm, and fall back cleanly to a saved replay when
live model calls are unavailable. Never say a replay is live.

## Before the room (5 minutes setup)

1. Start the stack from the repository root:

   ```bash
   docker compose up --build
   ```

2. Open the console at http://localhost:8501 and the fault lab at
   http://localhost:8502. Keep the lab open in a second window or tab.
3. Confirm model settings are present in the environment (or the ignored `.env`); never
   print or open `.env`. If the provider quota is exhausted, skip the live calls and use
   the Replay path below, announced clearly.
4. In the fault lab, click **Reset** and confirm pipeline health is clean and the latest
   signal list is empty. The lab is a simulated test lab: it has a persistent note and
   Simulated badges, it is published on host loopback only, and the agent cannot reach
   it.

**Timing and honesty limits (measured in the latest eval, 1 run per scenario):** agent
runs averaged 175.2 s, with the bad configuration scenario at 141.9 s and the holiday
false alarm scenario at 175.9 s. A 5-minute slot cannot reliably finish two live model
investigations plus a
send-back rerun, so the script runs one fault live and uses a clearly announced Replay
for the second case if time or quota is short. The console may need a **manual page
refresh after a job finishes** to show the final summary or approval package. Live
answers can vary; the expected outcomes below are from saved real runs, not claims about
every new run.

## Minute-by-minute runbook

### 0:00-0:20 - Opening and safety (20 s)

- Show the console map and the fault lab side by side.
- Say: "All platform data and faults are simulated. The agent is read-only, writes only
  its own job folders and decision log, never applies changes, and stops at the human
  gate. Every proposed diff is labelled NOT APPLIED."
- Point out the fault lab's simulated badges and its link to the new signal in the
  console.

### 0:20-2:35 - Real fault, live: bad configuration value (2 min 15 s)

1. In the fault lab, find **Bad config value** under the configuration class and click
   **Inject**. Confirm the simulated-fault dialog. Watch the pipeline node light and the
   progress text while the fault runs.
2. When it finishes, click **Open new signal in console** (or use the console's **New
   signals** rail and **Investigate**). The job starts on port 8501.
3. While it runs, narrate the real trace: bootstrap evidence (run history, failed
   checks, logs, config/git history), competing hypotheses, evidence collection, verify,
   skeptic, confidence. Use **Explore** to reveal evidence nodes and click a node to open
   its side sheet. Use **Calm** if the room prefers still motion.
4. Expected outcome from saved real runs (new live run may differ):
   - Verdict `confirmed`, confidence `high`, severity `critical`.
   - Root cause: `config/pipeline.yaml` `quality.min_summary_rows` raised from `100` to
     `50000`; `summary_populated` measured `252.0` against threshold `50000.0`.
   - Latest eval saved run had two read-only options (config revert and a permission
     option), both labelled **NOT APPLIED**; the older practice saved run is
     diagnosis-only with no options. Present whatever the live package actually shows.
5. If the job has not finished by **2:35**, or the model returns an error or quota
   message, switch to the replay fallback now:
   - In the console **Cases** rail, open the saved bad configuration value case (eval or
     practice), press **Replay investigation**.
   - Say explicitly: **"This is a replay of a saved run, not a live investigation."**
     The console shows the Replay badge and saved-file notice. Do not present replay
     output as live.
   - If the console does not show the finished live job, refresh the page once (known
     limit).

### 2:35-3:15 - Approve and send back (40 s)

Use the live package if the live job finished; replay decisions are isolated local
records and do not rerun the agent.

1. Open **Fix and decide** (or step 3 **What to do**). Show the one-screen summary,
   proposed diff with **NOT APPLIED**, risks, validation, rollback, and the three
   buttons: **Approve** (gold check), **Reject** (rose cross), **Send back** (sky
   return).
2. **Approve** with a reviewer name and short comment. Say: "Approval records a decision
   only: it appends reviewer, time and package hash to
   `approval_packages/decision_log.jsonl` inside the agent job folder. Nothing is
   executed, no file or table changes, and the option stays `applied=false`."
3. **Send back** with a required comment, for example: "Confirm the intended threshold
   of 100 and keep the validation rerun step." Say: "Send back reruns the investigation
   with this comment as human guidance and creates a new package version v2 chained by
   previous version and hash." The rerun is a live model call and may take a couple of
   minutes; in the 5-minute slot show that it starts and, if it finishes, open v2 and
   compare its hash. If it is still running at 3:15, say so and continue; do not claim
   v2 is complete until it is.
4. If you are on the replay path, label it: approve/send back in replay are recorded in
   the isolated replay decision log only, and send back does not trigger a live rerun.

### 3:15-4:35 - False alarm (1 min 20 s)

1. Reset the fault lab and confirm the fault is cleared.
2. **Preferred live option** only if you have pre-warmed/fast model access or a longer
   slot: inject **Holiday false alarm**, open the new signal in the console, and
   **Investigate**. It takes about 175.9 s in the latest eval, so it does not reliably
   fit a strict 5-minute slot after the first live run.
3. **Strict 5-minute option (replay):** in the console **Cases** rail, open the saved
   holiday false alarm case (practice or evaluation) and press **Replay
   investigation**. Say clearly: **"This is a replay of a saved run, not a live
   investigation."**
4. Expected outcome from saved real runs: verdict `false_alarm`, confidence `high`.
   The 2026-12-18 volume drop is a scheduled Regional carrier holiday in
   `config/calendar.yaml`; layer counts reconcile and runs/checks are healthy. No
   repository change is proposed; the report recommends monitoring/annotating expected
   holiday volume.

### 4:35-5:00 - Close and limits (25 s)

- Point to `approval_packages/README.md`, the package `report.md` + `package.json` +
  `trace.jsonl`, and the append-only decision log.
- State measured limits honestly:
  - Latest eval is 12 scenarios, 1 run each, simulated and predates later fixes; the
    baseline wins detection (11/12 vs 10/12), root cause (8/12 vs 7/12) and cost/time,
    while the agent leads citation validity, unsupported claims and grouping.
  - Two eval runs (SQL join duplicates and network connectivity failure) ended with
    `LLMValidationError` and have no approval package; their error artifacts are listed
    in `approval_packages/README.md`.
  - The console may need a page refresh after a job finishes.
  - Nothing was applied; the fault was injected only into the simulated lab and must be
    reset before leaving (do not commit an injected fault or any secret).

## Replay fallback script (say this verbatim)

> "Live model calls are unavailable or did not finish in the slot, so I am switching to
> the saved run. This is a **replay** of a real saved run, clearly labelled Replay in the
> console, not a new live investigation. The package and trace are the saved artifacts."

Click **Replay investigation** and show the Replay badge/saved-file notice before
narrating the result.

## Cleanup after the demo

- Click **Reset** in the fault lab and verify the pipeline is healthy with zero new
  signals.
- Check `git status` and do not commit `runtime/fault_state.json` or any injected fault.
- Do not print or commit `.env` or any secret.

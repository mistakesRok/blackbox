---
name: blackbox
description: >-
  Parses Google Antigravity JSONL session transcripts into a searchable ledger of
  user requests, anomaly signals, nearby response context, and final states, then
  helps the user compare incidents and develop evidence-backed mitigation policies.
  Use for `/blackbox`, historical Antigravity incident diagnosis, cross-session
  failure analysis, or agent-policy work grounded in past sessions.
---

# Blackbox Forensic Policy Synthesis Skill

Use this workflow to investigate historical Antigravity agent failures via [blackbox.py](./scripts/blackbox.py), then review the evidence and discuss possible mitigation policies with the user.

Conceptually, Blackbox acts as a forensic flight-data recorder for Antigravity sessions: it preserves the evidence needed to reconstruct failures without carrying the full operational noise of every transcript.

> Blackbox reduces high-volume agent transcripts into high-signal forensic evidence so users can isolate behaviors they want to mitigate, determine whether a specific failure is isolated or symptomatic of a deeper systemic flaw, and formulate appropriately scoped, evidence-backed global policies that address the true cause without overfitting or overcorrecting.

Blackbox is ultimately a **global policy-engineering system**. Transcript compression, anomaly extraction, cohort search, and human root-cause analysis are supporting mechanisms. Their purpose is to help a user move from a noisy Antigravity incident to a defensible mitigation policy for `GEMINI.md`, `AGENTS.md`, or another Antigravity instruction layer selected by the user.

Blackbox supports Antigravity session data only. Another agent may operate this workflow against Antigravity artifacts, but that does not add support for the other agent's own session format.

---

## Core Assets & Context Rules

| Asset | Location | Purpose |
| :--- | :--- | :--- |
| **CLI Engine** | [blackbox.py](./scripts/blackbox.py) | Ledger search, incident retrieval, recording, prompt summarization, and chain verification |
| **Unified Ledger** | Source checkout: beside `SKILL.md`; installed plugin: `~/.local/share/blackbox/blackbox.json` | Single-file ledger (`"index"` for search/sync, `"reports"` for hash-chained incident reports). Override with `BLACKBOX_LEDGER` or `BLACKBOX_DATA_DIR`. |
| **Antigravity Rules** | `~/.gemini/config/GEMINI.md`, a relevant `AGENTS.md`, or another user-selected instruction file | Candidate target for evidence-backed mitigation policies |
| **Raw Transcripts** | `~/.gemini/antigravity-cli/brain/<session-id>/.system_generated/logs/` | Source `.jsonl` logs for targeted `@step` inspection |

**Critical Context Rule:** **NEVER load the entire `blackbox.json` ledger into the agent's context.** Access it through [blackbox.py](./scripts/blackbox.py) CLI commands or targeted in-memory Python scripts so only compact incident slices enter your context window.

*(Note: `"index"` ends with a consolidated `non_problematic` entry for clean sessions that have no `"reports"` block; always use `blackbox._split_index_entries(data["index"])` when querying the ledger in Python. Recording the first completed session creates `blackbox.json` if it does not exist.)*

Resolve the directory containing this `SKILL.md` and run the examples from that directory. Do not assume a fixed installation path; Antigravity may load the skill from a source checkout, a workspace, or an installed plugin.

---

## Agent Execution Workflow

### Step 1: Generate & Seal Analyses for Unprocessed Sessions
If initializing on a new machine or analyzing recent sessions, parse completed transcripts into compressed incident analyses, store only those analyses (or compact metadata for clean sessions) in the ledger, exclude the active conversation ID, and verify the chain. Supply the active session ID before bulk syncing; if it is unknown, record specific completed sessions instead:

```powershell
$env:ACTIVE_SESSION_ID = "<current-session-id-if-known>"
@'
import os, sys
sys.path.insert(0, os.path.abspath("scripts"))
import blackbox

ledger = blackbox.load_ledger()
block_entries, clean_sessions = blackbox._split_index_entries(ledger.get("index", []))
recorded_sids = {e["session_id"] for e in block_entries} | {s["session_id"] for s in clean_sessions}
active_sid = os.environ.get("ACTIVE_SESSION_ID", "")

new_paths = []
if os.path.isdir(blackbox.BRAIN_DIR):
    for entry in os.listdir(blackbox.BRAIN_DIR):
        if entry in recorded_sids or entry == active_sid:
            continue
        p = blackbox.resolve_transcript_path(entry)
        if p:
            new_paths.append((os.path.getmtime(p), p))

new_paths.sort(key=lambda x: x[0], reverse=True)
incidents = [blackbox.parse_transcript_to_incident(p) for _, p in new_paths]
if incidents:
    res = blackbox.record_sessions(incidents)
    added_blocks = [(blk["block_index"], blk.get("user_requests", [])) for blk, _, is_new in res if is_new and blk is not None]
    print(f"ADDED_INCIDENT_BLOCKS={len(added_blocks)} VERIFY={blackbox.verify_chain()}")
    for bidx, reqs in added_blocks:
        oversized = [i for i, r in enumerate(reqs, 1) if len(r) > blackbox.LARGE_PROMPT_THRESHOLD]
        if oversized:
            print(f"SUMMARIZE_NEEDED block={bidx} prompts={oversized}")
else:
    print("UP_TO_DATE=True")
'@ | python -
```

Or record a specific session directly:
```powershell
python scripts/blackbox.py record <session_id_or_prefix>
```

* If `record` outputs **`[AGENT ACTION REQUIRED]`** (prompts `> 350` chars), summarize those prompts to keep the ledger compact and re-seal the chain:
  ```powershell
  python scripts/blackbox.py summarize <block_index> --prompt <num> "<concise intent summary>"
  ```
* Confirm ledger integrity whenever blocks are added or summarized:
  ```powershell
  python scripts/blackbox.py verify
  ```

---

### Step 2: Retrieve Incident Evidence (`search` / `list` -> `get`, or Cohort Mining)

**For a specific topic, tool, or session:**
1. Find matching blocks without loading full reports:
   ```powershell
   python scripts/blackbox.py list
   python scripts/blackbox.py search "<keywords>"
   ```
   Search matches titles, tags, referenced files, stored user requests, and last-state text. It does not search full anomaly traces.
2. Pull only the target incident report(s):
   ```powershell
   python scripts/blackbox.py get <block_index_or_session_id>
   ```
   *(Pass `--json` if you need raw fields.)*

**For cross-fleet pattern & rebuke mining:**
Filter in memory using Python and print only the top matching cohorts and recurring anomaly text patterns. These groupings are leads for investigation, not confirmed root-cause diagnoses:

```powershell
@'
import os, sys
from collections import Counter
sys.path.insert(0, os.path.abspath("scripts"))
import blackbox

data = blackbox.load_ledger()
block_entries, _ = blackbox._split_index_entries(data.get("index", []))

hot = []
err_roots = Counter()
for idx, rep in zip(block_entries, data["reports"]):
    ans = rep.get("anomalies", [])
    rebukes = sum(len(a["steps"]) for a in ans if a["error"] == "[USER_REBUKE]")
    for a in ans:
        tail = (a.get("trace", "").splitlines() or [""])[-1][:80]
        err_roots[(a["error"], tail)] += len(a["steps"])
    if rebukes or idx["metrics"].get("thrash", 0) >= 3:
        hot.append((rebukes, idx["metrics"]["thrash"], idx["block_index"], idx["session_name"], idx["session_id"][:8]))

hot.sort(reverse=True)
print("TOP_HOT_SESSIONS:")
for row in hot[:15]:
    print(" ", row)
print("TOP_RECURRING_PATTERNS:")
for k, v in err_roots.most_common(15):
    print(f"  {v}x {k[0]} | {k[1]}")
'@ | python -
```

**What to inspect inside each incident report:**
* `anomalies[].error`:
  * `[USER_REBUKE]` — explicit user correction, frustration, or rollback demand (check `turn_tools` sprawl).
  * `[ERROR: partial failure (exit 0)]` — silent exceptions masked by an `exit 0` command.
  * `[ERROR: task log]` — errors buried inside background `manage_task` logs.
  * `[ERROR: exit N]`, `[ERROR: invalid tool call]`, `[ERROR]`, `[API_ERROR]`.
* `steps` — lists occurrences consolidated under the same anomaly signal.
* `recovery_steps`, `pivot_thinking`, `corrective_tools`, `pivot_response` — provides nearby context from the first planner response found within the next nine parsed records. It may suggest a recovery attempt, but does not establish that the attempt resolved the failure.

---

### Step 3: Surgical `@step` Transcript Drill-Down (Only When Needed)
If an incident report flags a critical `[USER_REBUKE]` or multi-turn failure whose compressed trace lacks full context (e.g., exact tool arguments or planner reasoning right before failure), read **only the targeted step slice** from the raw `.jsonl` file:

```powershell
$env:TARGET_SID = "<full-session-id>"
$env:STEP_MIN = "75"
$env:STEP_MAX = "90"
@'
import json, os, sys
sys.path.insert(0, os.path.abspath("scripts"))
import blackbox

p = blackbox.resolve_transcript_path(os.environ["TARGET_SID"])
lo, hi = int(os.environ["STEP_MIN"]), int(os.environ["STEP_MAX"])
with open(p, "r", encoding="utf-8", errors="ignore") as f:
    for i, line in enumerate(f):
        if line.strip():
            rec = json.loads(line)
            step = rec.get("step_index", i)
            if not lo <= step <= hi:
                continue
            print(f"@{step} [{rec.get('type')}] status={rec.get('status')}")
            if rec.get("thinking"):
                print("  THINK:", rec["thinking"][:300])
            if rec.get("tool_calls"):
                print("  TOOLS:", [(t.get("name"), t.get("args", t.get("arguments"))) for t in rec["tool_calls"]])
            if rec.get("content"):
                print("  CONTENT:", rec["content"][:500])
'@ | python -
```

---

### Step 4: Discuss the Failure Mode & Possible Mitigations

Blackbox supplies signals and compressed evidence. Review them with the user, determine the underlying failure mode together, and discuss possible mitigation policies. The parser's anomaly labels alone do not establish the cause.

1. **Review the Evidence Together:** Show the relevant incident report, nearby transcript steps when needed, and related cases. Distinguish a repeated signal from a repeated failure mode.
2. **Determine the Failure Mode with the User:**
   * **Mechanical / Platform Defect** -> consider an Antigravity execution rule (shell quoting/escaping, background process hygiene, read-before-edit, command/tool contract validation).
   * **Cognitive / Behavioral Pathology** -> consider an Antigravity behavioral rule:
     * *Semantic Context Amnesia* (ignoring active workspace/conversation entities during search/interpretation).
     * *Ontological Impedance Mismatch* (mutating the wrong persistence layer—files vs. registry vs. volatile UI/runtime state).
     * *Brute-Force Thrashing* (repeating broken variations instead of stepping back to test fundamentals).
     * *Complexity Bias / Golden Reference Blindness* (reverse-engineering internals instead of replicating a working reference or native primitive).
     * *Rollback Paralysis / Speculative Masking* (over-deliberating during an undo, or faking/masking broken execution instead of reporting limits honestly).
3. **Discuss Candidate Mitigations:** Read the user-selected Antigravity policy file before proposing changes, then compare possible rules and their scope. If drafting a rule:
   * **Avoid brittle micro-rules:** Do not hardcode one-off filenames, arbitrary retry numbers, or single-app quirks; extract the reusable structural invariant.
   * **Avoid vague platitudes:** Every rule must state an observable trigger condition and a concrete required or forbidden action.
   * **Match file conventions:** Preserve the target file's established headings, syntax, and level of specificity.
4. **Support Any Proposed Rule with Evidence:**
   * Cite exact **Block `#N`**, **Session ID**, **`@step` index**, and failure/recovery evidence for every proposed rule.
   * Explicitly designate each rule's target Antigravity instruction file.
   * Modify global policy files when the user asks to apply the discussed rule. An earlier instruction to apply updates directly also authorizes that action.

<p align="center">
  <img src="assets/logo.svg" width="128" alt="Blackbox logo">
</p>

<h1 align="center">Blackbox</h1>

<p align="center">
  <a href="https://github.com/mistakesrok/blackbox/actions/workflows/test.yml"><img src="https://github.com/mistakesrok/blackbox/actions/workflows/test.yml/badge.svg" alt="Test status"></a>
  <a href="https://github.com/mistakesrok/blackbox/releases/latest"><img src="https://img.shields.io/github/v/release/mistakesrok/blackbox" alt="Latest release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/mistakesrok/blackbox" alt="MIT license"></a>
</p>

Qualitative forensic analysis of AGY session transcripts allows your assistant to pinpoint the underlying mechanisms of failure modes. The aim is to enhance the efficacy of your `AGENTS.md` with policies that precisely address difficulties and failures during task execution.

```bash
agy plugin install https://github.com/mistakesrok/blackbox
```

Start a new Antigravity conversation and invoke `/blackbox`, or describe the historical Antigravity incident you want to investigate.

**Historical calibration:** 339 sessions reduced from 87.57 MB to 1.47 MB—a 98.32% serialized corpus-size reduction. [Methodology and limitations](./skills/blackbox/references/BENCHMARKS.md)

Blackbox supports Google Antigravity session data exclusively. Another agent can operate the workflow against Antigravity artifacts, but Blackbox does not parse or claim support for that agent's own session format. Python 3.10 or newer is required; the CLI otherwise uses only the Python standard library.

## Why Blackbox exists

> Blackbox reduces high-volume agent transcripts into high-signal forensic evidence so users can isolate behaviors they want to mitigate, determine whether a specific failure is isolated or symptomatic of a deeper systemic flaw, and formulate appropriately scoped, evidence-backed policies (`AGENTS.md` rules/instructions) that address the true cause without overfitting or overcorrecting.

Raw agent transcripts contain valuable evidence, but that evidence is buried among terminal dumps, source-file reads, repeated metadata, successful tool chatter, background-task output, and internal execution machinery. Reading the complete transcript is expensive and makes recurring behavioral patterns difficult to see.

Blackbox reduces that noise while preserving the evidence needed to:

- isolate a user-selected behavior or failure mode;
- reconstruct its triggers, consequences, possible recovery attempts, and last captured state;
- compare related incidents across sessions;
- determine whether a specific failure is isolated or a symptom of a deeper flaw;
- distinguish mechanical defects from cognitive or behavioral pathologies; and
- discuss an appropriately scoped global policy for the identified cause.

The desired progression is:

```text
Raw transcripts
    -> high-signal incident evidence
    -> target behavior
    -> cross-session pattern
    -> root cause
    -> global mitigation policy
```

The resulting policy may be narrow, moderately generalized, or foundational. Its scope should follow the evidence—not the apparent size of the original incident.

## From incident to policy

| Stage | Illustrative example |
| --- | --- |
| Incident | An agent repeatedly applies plausible local fixes without checking the software's upstream documentation. |
| Blackbox evidence | Repeated tool attempts, failed commands, user corrections, and nearby response context are preserved together. |
| User-and-agent analysis | The first internally coherent approach was treated as a solution before its premises and feasibility were verified. |
| Policy | Before materially changing third-party software, check current primary sources and reconcile them with the local evidence. |

Blackbox extracts the evidence; it does not declare the root cause automatically. The user and agent determine the failure mode together and decide what policy the evidence supports.

## What it produces

Blackbox maintains one `blackbox.json` ledger with an index and incident reports:

- **`index`** — compact searchable metadata: session ID, title, date, and semantic tags; incident entries also include referenced files and metrics.
- **`reports`** — compressed incident evidence: user intent, anomaly signals, nearby response context, and the last captured response or state.

Incident reports are linked through a SHA-256 hash chain. Clean sessions are listed in a compact `non_problematic` section of the index without a full report block. The ledger stores extracted user requests, grouped anomaly signals, selected traces and nearby response details, and a last-state summary in the `final_resolution` field. It is a compressed forensic representation, not a line-preserving copy of the transcript.

Blackbox is not intended to be a complete dialogue viewer. It intentionally prioritizes evidence useful for forensic diagnosis and policy formation over conversational completeness.

As a bonus, the compact index also makes Blackbox an efficient transcript query tool. You can search session titles, semantic tags, touched files, stored user requests, and final resolutions, then retrieve a matching incident report or inspect the cited raw transcript steps for more context.

## What it detects

- User messages matching the parser's rebuke patterns
- Repeated tool invocations and consecutive error events counted as thrashing
- Recognized nonzero exit codes and error indicators
- Recognized exception text inside commands that report exit code `0`
- Errors parsed from recognized background-task completion records
- `ERROR_MESSAGE` records stored as API errors
- A nearby planner response that may show an attempted recovery
- File names extracted from recognized tool arguments and command text
- Recurring anomalies grouped by normalized tool and extracted error text

These are rule-based detections and extracts in `blackbox.py`, not an exhaustive classifier. A match is a signal for investigation; the user and agent determine the underlying failure mode from the evidence.

## Workflow

1. **Parse and reduce** a transcript into an incident analysis. The parser reads JSONL records, extracts user requests and anomaly signals, consolidates matching occurrences, and gathers limited nearby response context.
2. **Record** that analysis—not the transcript itself—in the hash-chained ledger. Sessions with no detected anomalies are stored as compact index metadata.
3. **Search** the compact index by session title, semantic tags, files, stored user requests, or final resolution. This does not search the full anomaly traces.
4. **Retrieve** the relevant incident analysis.
5. **Drill down** into targeted raw transcript steps when the compressed evidence is insufficient.
6. **Compare** related analyses with the user and examine the underlying transcript when needed.
7. **Determine together** which failure mode the evidence supports and whether it is local or systemic.
8. **Discuss** possible mitigation policies and the scope each would require.

See [SKILL.md](./skills/blackbox/SKILL.md) for the complete agent operating procedure.

## Command-line usage

From a source checkout, Blackbox looks for Antigravity data under:

```text
~/.gemini/antigravity-cli/
├── brain/<session-id>/.system_generated/logs/
└── conversation_summaries.db
```

Parse and store a compressed incident analysis from a session ID, prefix, or transcript path:

```bash
python skills/blackbox/scripts/blackbox.py record <session-id-or-transcript.jsonl>
```

Search and retrieve evidence:

```bash
python skills/blackbox/scripts/blackbox.py search "ignored user instruction"
python skills/blackbox/scripts/blackbox.py get <block-index-or-session-id>
```

Inspect the ledger and verify its chain:

```bash
python skills/blackbox/scripts/blackbox.py list
python skills/blackbox/scripts/blackbox.py verify
```

Replace an oversized stored user request with a concise intent summary (the ledger is re-sealed afterward):

```bash
python skills/blackbox/scripts/blackbox.py summarize <block-index> --prompt <number> "<concise intent>"
```

Run `python skills/blackbox/scripts/blackbox.py --help` or `<command> --help` for the complete CLI syntax.

## Development-corpus benchmark

Development history reports a calibration of 339 Antigravity sessions. These figures describe that historical run; this repository does not include its transcript corpus or assertion suite for reproduction:

| Metric | Result |
| --- | ---: |
| Sessions audited | 339 |
| Raw transcript corpus | 87.57 MB |
| Compressed Blackbox corpus | 1.47 MB |
| Corpus-size reduction | **98.32% (59.5x)** |
| Historical development checks | **138/138 passing** |
| Sessions containing detected anomalies | 241/339 (71.1%) |
| Sessions containing user rebukes | 57/339 (16.8%) |
| Raw anomaly occurrences | 1,499 |

These are observed results from one historical corpus, showing the kinds of analytics Blackbox can support; they are not guaranteed values for another corpus. The reported reduction compares raw transcript bytes with serialized incident-record bytes; it is not a tokenizer-measured token reduction. The 138/138 figure records historical development checks, not an analytics metric emitted by a normal run, and the assertion suite is not included in this repository. The 1,499 detected anomaly occurrences were reported under seven failure-mode signals. Those signals are evidence for investigating underlying failure modes; the benchmark does not count the modes themselves. See [BENCHMARKS.md](./skills/blackbox/references/BENCHMARKS.md) for the breakdown, methodology, and limits.

## How the methodology emerged

Blackbox did not begin with its final methodology. The first approach moved in the opposite direction:

1. **Begin with a context-conservative entry strategy**
   Blackbox was conceived to support the formation of effective forensic mitigation policies. Because the source transcripts were enormous, development began with the smallest sessions so evidence-extraction methods could be explored without overwhelming the working context. Context conservation shaped the initial approach while forensic policy formation remained its purpose.

2. **Apply highly forensic filtering immediately**
   We tried to identify and discard sessions—or large portions of sessions—that appeared to contain no meaningful forensic evidence.

3. **Encounter repeated limitations and pivot several times**
   Small sessions did not expose enough of the real failure taxonomy. They encouraged rules that worked on simple cases but had not been challenged by complex tool chains, truncated outputs, hidden errors, behavioral failures, and contradictory signals.

4. **Reach the central inversion**
   Instead of beginning with compression and asking what could be discarded, begin with the richest, messiest sessions and ask what must never be lost.

5. **Loosen filtering and process the largest sessions first**
   Conservative noise reduction proceeded in batches of ten transcripts, moving from the largest files to the smallest. Early filtering targeted only clearly nonessential material.

6. **Establish qualitative guardrails**
   Qualitative analysis established guardrails for preserving forensic evidence in scenarios the process had not been explicitly tested against.

7. **Reverse the process and reduce residual noise**
   Once the guardrails were in place, the process was reversed to reduce residual noise, beginning with the smallest and least forensically significant sessions and working back upward toward the sessions that formed the golden dataset. Refinements were applied cautiously and incrementally.

During both passes—from largest to smallest and then from smallest back to largest—the compressed results from each batch were compared with the complete `transcript_full.jsonl` source records to verify the fidelity of the target forensics.

> Starting small was a rational, context-conservative way to enter an enormous corpus, but it also revealed how easily a filter can overfit before it understands the full range of evidence. Largest-first discovery supplied the behavioral diversity needed to define what the filter was never allowed to lose.

During development, manually reviewed transcripts established what the filter needed to preserve and what it could safely remove. Those reference examples guided the rules now implemented in `blackbox.py`; the original transcripts and a separate historical validation suite are not included or run automatically here.

## Privacy and repository hygiene

Transcripts and `blackbox.json` can contain private prompts, local paths, tool output, and failure traces. Review generated evidence before sharing it. The default ignore rules exclude local ledgers and private transcript-evidence exports. A source checkout stores the ledger beside the skill; an installed plugin stores it outside the read-only bundle at `~/.local/share/blackbox/blackbox.json`. Set `BLACKBOX_LEDGER` or `BLACKBOX_DATA_DIR` to choose another private location.

## Scope and status

Blackbox targets Antigravity JSONL transcripts and optionally reads the local conversation summaries database for session titles, dates, and workspace metadata. The CLI and operating workflow are packaged as an Antigravity-native plugin. Public tests cover ledger recording, search, retrieval, and chain verification; the private historical corpus and its original golden validation suite are not distributed.

# Benchmark Notes

## Historical 339-session calibration

The latest complete benchmark preserved in the development transcripts reports:

| Metric | Result |
| --- | ---: |
| Sessions | 339 |
| Session sizes | 800 B to 3.66 MB |
| Raw corpus | 91,827,553 bytes (87.57 MB) |
| Compressed Blackbox corpus | 1,543,511 bytes (1.47 MB) |
| Size reduction | 98.32% |
| Reduction ratio | 59.5x |
| Golden regression assertions | 138 passing, 0 failing |
| Sessions with anomalies | 241 (71.1%) |
| Sessions with user rebukes | 57 (16.8%) |
| Total user rebukes | 94 |
| Raw anomaly occurrences | 1,499 |

### Calibration method

The objective from the beginning was forensic mitigation-policy formation. Because the source transcripts were enormous, development initially used a context-conservative, small-session-first entry strategy with aggressive filtering. Context conservation was a practical constraint on how to approach the corpus—not the goal of the system. That strategy required several pivots because the smallest sessions did not expose enough behavioral variety to define a reliable forensic taxonomy. The final calibration inverted the traversal strategy:

1. Loosen detection to favor recall.
2. Process the largest and most behaviorally diverse sessions first, in batches of roughly ten.
3. Manually review each batch against its complete source transcripts. The verified examples establish what evidence must be retained and what is genuine noise; together they form the golden reference set.
4. Once the evidence-preservation guardrails are established, reverse direction: start with the smallest, least significant sessions and move back toward the golden reference set while reducing residual noise cautiously.
5. Compare compressed results with complete source transcripts in both passes to check that the forensic evidence remains faithful.

The current `blackbox.py` implements the rules refined through that review process. The original reference transcripts are not included here. The reported 138/138 figure refers to a separate historical validation check against known examples; it is not a metric produced by an ordinary Blackbox run, and its suite is not included or reproducible from this repository.

### Interpretation

- **98.32%** is serialized corpus-size reduction, not a guaranteed token reduction for every model or tokenizer.
- **138/138 passing** records the result of that historical development check; it does not prove that every possible incident was detected.
- **71.1% anomaly incidence** describes this development corpus, not agent sessions in general.
- **16.8% user-rebuke incidence** depends on the calibrated rebuke detector and this corpus's interaction style.

The development transcript reports **1,499 detected anomaly occurrences** under seven failure-mode signals. Its longer breakdown separates nonzero exits by exit code; those rows are combined below:

| Failure-mode signal | Occurrences |
| --- | ---: |
| Nonzero command exit (`[ERROR: exit N]`) | 1,094 |
| Model or API error (`[API_ERROR]`) | 115 |
| User rebuke (`[USER_REBUKE]`) | 94 |
| Partial failure despite exit `0` (`[ERROR: partial failure (exit 0)]`) | 94 |
| Other tool or system error (`[ERROR]`) | 86 |
| Error in a background task log (`[ERROR: task log]`) | 12 |
| Invalid tool call (`[ERROR: invalid tool call]`) | 4 |
| **Total** | **1,499** |

These seven signals point to possible failures. At this stage, the user and agent review the surrounding evidence together, determine the underlying failure mode, and discuss possible mitigation policies. Several signal occurrences may reflect the same mode.

The development dialogue describes a later diagnostic stage that distinguishes mechanical, shell, and process defects from cognitive or behavioral failures. It names examples of the latter: semantic context amnesia, ontological impedance mismatch, brute-forcing non-viable execution, complexity bias or golden-reference blindness, and rollback paralysis. An earlier passage lists six concrete anti-patterns observed in the first 30 largest sessions. Neither passage gives a final, non-overlapping count of failure modes across all 339 sessions, so this benchmark reports the measured signals without assigning a corpus-wide mode count.

These numbers should be presented as historical development benchmarks until a public, reproducible benchmark corpus is available.

#!/usr/bin/env python3
"""Explore dialogue-only failure signals near the end of Antigravity sessions.

This is an exploratory aid, not a failure-mode classifier. It reads JSONL
transcripts, retains USER_INPUT text and PLANNER_RESPONSE content, counts
keyword signals, deduplicates identical candidate user messages, and writes a
small evidence report with source step numbers for manual review.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
import sys


SIGNALS = {
    "correction_or_disagreement": [
        "no", "wrong", "that's not", "that is not", "not what", "i said",
        "i asked", "i didn't", "i did not", "you didn't", "you did not",
        "you misunderstood", "that's incorrect", "that is incorrect",
    ],
    "failure_or_error": [
        "error", "failed", "failure", "exception", "not found", "doesn't work",
        "does not work", "didn't work", "did not work", "couldn't", "could not",
        "broken", "problem",
    ],
    "repetition_or_thrashing": [
        "again", "still", "same thing", "same error", "multiple times",
        "keep doing", "keeps doing", "repeatedly", "over and over",
    ],
    "rollback_or_reversal": [
        "revert", "undo", "restore", "roll back", "put it back", "go back",
        "reversed", "reversal",
    ],
    "frustration": [
        "fuck", "fucking", "idiot", "stupid", "pissed", "oh my god",
        "jesus christ", "for god's sake", "come on",
    ],
    "scope_or_instruction_miss": [
        "i only asked", "i just asked", "i didn't ask", "i did not ask",
        "that's not what i", "that is not what i", "don't do", "do not do",
        "you were supposed to", "i told you",
    ],
}

TAG_RE = re.compile(r"</?(?:USER_REQUEST|ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)[^>]*>", re.I)
SPACE_RE = re.compile(r"\s+")


def clean_dialogue(value: object) -> str:
    text = str(value or "")
    text = TAG_RE.sub(" ", text)
    return SPACE_RE.sub(" ", text).strip()


def matching_signals(text: str) -> list[str]:
    folded = text.casefold()
    found = []
    for category, terms in SIGNALS.items():
        if any(term in folded for term in terms):
            found.append(category)
    return found


def read_dialogue(path: Path) -> tuple[list[dict], int]:
    dialogue = []
    malformed = 0
    with path.open("r", encoding="utf-8", errors="replace") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                malformed += 1
                continue
            record_type = record.get("type")
            if record_type == "USER_INPUT":
                text = clean_dialogue(record.get("content"))
                speaker = "USER"
            elif record_type == "PLANNER_RESPONSE":
                # Deliberately omit internal thinking and tool calls.
                text = clean_dialogue(record.get("content"))
                speaker = "ASSISTANT"
            else:
                continue
            if not text:
                continue
            dialogue.append({
                "line": line_no,
                "step": record.get("step_index", line_no - 1),
                "time": record.get("created_at", ""),
                "speaker": speaker,
                "text": text,
            })
    return dialogue, malformed


def normalized_unique_key(text: str) -> str:
    return SPACE_RE.sub(" ", re.sub(r"[^\w\s]", " ", text.casefold())).strip()


def analyze(path: Path, tail_fraction: float, excerpt_chars: int) -> str:
    dialogue, malformed = read_dialogue(path)
    if not dialogue:
        return f"## {path}\n\nNo dialogue records found.\n"

    tail_start = int(len(dialogue) * (1 - tail_fraction))
    tail = dialogue[tail_start:]
    all_counts = Counter(tag for item in dialogue for tag in matching_signals(item["text"]))
    tail_counts = Counter(tag for item in tail for tag in matching_signals(item["text"]))

    candidate_users = []
    seen = set()
    for i, item in enumerate(tail):
        tags = matching_signals(item["text"])
        if item["speaker"] != "USER" or not tags:
            continue
        key = normalized_unique_key(item["text"])
        if key in seen:
            continue
        seen.add(key)
        candidate_users.append((i, item, tags))

    out = [
        f"## {path.parent.name}",
        "",
        f"Source: `{path}`",
        f"Dialogue records: {len(dialogue)}; tail scanned: {len(tail)} ({tail_fraction:.0%}); malformed JSONL lines skipped: {malformed}.",
        "",
        "### Heuristic signal counts",
        "",
        "| Signal | Whole dialogue | Tail |",
        "| --- | ---: | ---: |",
    ]
    for category in SIGNALS:
        out.append(f"| {category.replace('_', ' ')} | {all_counts[category]} | {tail_counts[category]} |")
    out.extend(["", f"Unique candidate user statements in tail: {len(candidate_users)}.", ""])

    if not candidate_users:
        out.append("No user dialogue matched the current keyword lists in the scanned tail.")
        return "\n".join(out) + "\n"

    out.extend(["### Candidate dialogue and nearby assistant reply", ""])
    for i, user_item, tags in candidate_users:
        out.append(
            f"#### Step {user_item['step']} — {', '.join(tags)}"
        )
        if user_item["time"]:
            out.append(f"Timestamp: {user_item['time']}")
        out.append(f"> USER: {user_item['text'][:excerpt_chars]}")
        followup = next(
            (candidate for candidate in tail[i + 1:]
             if candidate["speaker"] == "ASSISTANT"),
            None,
        )
        if followup:
            out.append(f"> ASSISTANT: {followup['text'][:excerpt_chars]}")
        out.append("")
    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcripts", nargs="+", type=Path, help="Full transcript JSONL paths")
    parser.add_argument("--tail-fraction", type=float, default=0.35,
                        help="Fraction of dialogue to show as tail evidence (default: 0.35)")
    parser.add_argument("--excerpt-chars", type=int, default=550,
                        help="Maximum characters per dialogue excerpt (default: 550)")
    parser.add_argument("--output", type=Path,
                        default=Path(__file__).resolve().parents[1] / "scratch" / "failure_mode_scan.md",
                        help="Markdown report path")
    args = parser.parse_args()
    if not 0 < args.tail_fraction <= 1:
        parser.error("--tail-fraction must be greater than 0 and at most 1")

    missing = [path for path in args.transcripts if not path.is_file()]
    if missing:
        parser.error("transcript not found: " + ", ".join(map(str, missing)))

    report = [
        "# Exploratory dialogue-only failure scan",
        "",
        f"Generated: {datetime.now().astimezone().isoformat(timespec='seconds')}",
        "",
        "This scan uses keyword signals to find candidate passages. Categories can overlap; counts are not counts of distinct failure modes. Review the cited source steps to decide which passages describe the same underlying behavior.",
        "",
    ]
    for path in args.transcripts:
        report.append(analyze(path, args.tail_fraction, args.excerpt_chars))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(report), encoding="utf-8")
    print(f"Wrote {args.output}")
    print(f"Transcripts scanned: {len(args.transcripts)}; dialogue only (USER_INPUT + PLANNER_RESPONSE content).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

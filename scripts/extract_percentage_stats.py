#!/usr/bin/env python3
"""Extract percentage claims and nearby context from Antigravity JSONL logs."""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path


PERCENT = re.compile(r"(?<!\w)(?:~|≈|about\s+)?\d+(?:\.\d+)?(?:\s*[–—-]\s*\d+(?:\.\d+)?)?\s*%", re.I)
RELEVANCE = re.compile(
    r"compress|reduc|overhead|saving|smaller|raw|incident|context|token|transcript|ledger|signal|noise|size",
    re.I,
)


@dataclass(frozen=True)
class Evidence:
    session: str
    file: str
    step: int | None
    timestamp: str | None
    source: str | None
    record_type: str | None
    percentages: tuple[str, ...]
    context: str
    relevance_score: int


def contexts(text: str) -> list[str]:
    paragraphs = [re.sub(r"\s+", " ", part).strip() for part in re.split(r"\n\s*\n|(?<=[.!?])\s+", text)]
    return [part for part in paragraphs if PERCENT.search(part)]


def extract(path: Path) -> list[Evidence]:
    session = path.parent.parent.parent.name if path.parent.name == "logs" else path.parent.name
    evidence = []
    seen = set()
    with path.open("r", encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            content = record.get("content")
            if not isinstance(content, str):
                continue
            for context in contexts(content):
                normalized = re.sub(r"\W+", " ", context).casefold().strip()
                if not normalized or normalized in seen:
                    continue
                seen.add(normalized)
                values = tuple(match.group(0).strip() for match in PERCENT.finditer(context))
                score = len(RELEVANCE.findall(context)) + (3 if record.get("type") == "PLANNER_RESPONSE" else 0)
                evidence.append(
                    Evidence(
                        session=session,
                        file=str(path),
                        step=record.get("step_index"),
                        timestamp=record.get("created_at"),
                        source=record.get("source"),
                        record_type=record.get("type"),
                        percentages=values,
                        context=context[:2000],
                        relevance_score=score,
                    )
                )
    return evidence


def write_markdown(path: Path, evidence: list[Evidence]) -> None:
    lines = [
        "# Transcript Percentage Evidence",
        "",
        "Generated mechanically from JSONL transcript content. These are candidate claims, not independently validated benchmarks.",
        "",
    ]
    for item in evidence:
        lines.extend(
            [
                f"## {', '.join(item.percentages)} — score {item.relevance_score}",
                "",
                f"- Session: `{item.session}`",
                f"- Step: `{item.step}`",
                f"- Timestamp: `{item.timestamp}`",
                f"- Record: `{item.source}/{item.record_type}`",
                "",
                item.context,
                "",
            ]
        )
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcripts", nargs="+", type=Path)
    parser.add_argument("--json", dest="json_output", type=Path, required=True)
    parser.add_argument("--markdown", type=Path, required=True)
    args = parser.parse_args()

    evidence = []
    for transcript in args.transcripts:
        evidence.extend(extract(transcript.resolve()))
    evidence.sort(key=lambda item: (-item.relevance_score, item.timestamp or "", item.step or -1))

    args.json_output.parent.mkdir(parents=True, exist_ok=True)
    args.markdown.parent.mkdir(parents=True, exist_ok=True)
    args.json_output.write_text(
        json.dumps([asdict(item) for item in evidence], indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    write_markdown(args.markdown, evidence)
    print(f"Extracted {len(evidence)} unique percentage contexts")


if __name__ == "__main__":
    main()

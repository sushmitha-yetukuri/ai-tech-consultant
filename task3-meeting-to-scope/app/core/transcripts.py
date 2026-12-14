"""Load timestamped transcripts and retain exact quote spans for traceability."""
from __future__ import annotations

import re
from pathlib import Path

from .schemas import TranscriptDocument, TranscriptLine, TranscriptSection

_TIMESTAMP_FIRST = re.compile(
    r"^\[?(?P<time>(?:\d{1,2}:)?\d{2}:\d{2}(?:[.,]\d+)?)\]?\s+(?P<speaker>[^:]+):\s*(?P<text>.+)$"
)
_SPEAKER_FIRST = re.compile(
    r"^(?P<speaker>[^:\[]+)\s+\[(?P<time>(?:\d{1,2}:)?\d{2}:\d{2}(?:[.,]\d+)?)\]:\s*(?P<text>.+)$"
)


class TranscriptFormatError(ValueError):
    """Raised when a transcript has no usable dialogue lines."""


class TranscriptLoader:
    """A generic loader for timestamped speaker lines and optional headings."""

    def load(self, path: Path) -> TranscriptDocument:
        return self.parse(path.read_text(encoding="utf-8"), title=path.stem)

    def parse(self, text: str, *, title: str = "Meeting") -> TranscriptDocument:
        sections: list[TranscriptSection] = []
        section_heading = "Conversation"
        section_lines: list[TranscriptLine] = []
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("#"):
                if section_lines:
                    sections.append(TranscriptSection(heading=section_heading, lines=section_lines))
                    section_lines = []
                heading = line.lstrip("#").strip()
                if heading:
                    section_heading = heading
                continue
            match = _TIMESTAMP_FIRST.match(line) or _SPEAKER_FIRST.match(line)
            if match:
                section_lines.append(TranscriptLine(timestamp=normalize_timestamp(match.group("time")),
                    speaker=match.group("speaker").strip(), utterance=match.group("text").strip()))
            else:
                # Preserve unknown-but-usable dialogue formats instead of rejecting user recordings.
                section_lines.append(TranscriptLine(timestamp=None, speaker="Unparsed speaker", utterance=line))
        if section_lines:
            sections.append(TranscriptSection(heading=section_heading, lines=section_lines))
        if not sections:
            raise TranscriptFormatError("Transcript contains no usable dialogue")
        return TranscriptDocument(title=title, sections=sections)


def normalize_timestamp(value: str) -> str:
    """Normalize comma milliseconds to a stable decimal separator."""
    return value.replace(",", ".")


def quote_is_present(document: TranscriptDocument, quote_timestamp: str | None, quote: str) -> bool:
    """Require extracted source quotes to match a transcript utterance exactly."""
    return any((line.timestamp == quote_timestamp) and quote in line.utterance
               for section in document.sections for line in section.lines)

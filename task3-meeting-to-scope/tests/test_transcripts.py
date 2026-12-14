import pytest
from app.core.transcripts import TranscriptLoader, quote_is_present


def test_loader_supports_timestamp_formats_headings_and_unknown_lines() -> None:
    doc = TranscriptLoader().parse("# Search\n[00:01:02] Maya: Find chairs\nSam [00:01:03]: Add filters\nUnformatted recording note", title="sample")
    assert len(doc.sections) == 1
    assert [line.speaker for line in doc.sections[0].lines] == ["Maya", "Sam", "Unparsed speaker"]
    assert quote_is_present(doc, "00:01:02", "Find chairs")
    assert not quote_is_present(doc, "00:01:04", "Find chairs")


def test_fixture_transcripts_load() -> None:
    from pathlib import Path
    loader = TranscriptLoader()
    for name in ("a.txt", "b.txt", "c.txt"):
        document = loader.load(Path("transcripts") / name)
        assert document.sections
        assert all(section.lines for section in document.sections)

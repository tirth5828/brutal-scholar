"""records.py: the plain-file format every new record uses."""
import pytest

from brutal_scholar.records import BadRecord, next_id, read_record, slug, write_record


def test_a_record_round_trips_meta_and_body(tmp_path):
    path = tmp_path / "p" / "project.md"
    meta = {"id": "proj-x", "title": "Ünïcode title", "venues": [{"key": "iclr", "year": 2027}], "pin": None}
    write_record(path, meta, "Some notes.\n\nMore.")
    got, body = read_record(path)
    assert got == meta
    assert body == "Some notes.\n\nMore.\n"
    assert b"\r" not in path.read_bytes()


def test_a_record_with_no_body_reads_an_empty_body(tmp_path):
    write_record(tmp_path / "a.md", {"id": "a"})
    assert read_record(tmp_path / "a.md") == ({"id": "a"}, "")


def test_a_broken_front_matter_names_the_file(tmp_path):
    (tmp_path / "bad.md").write_text("---\nid: [unclosed\n---\n", encoding="utf-8")
    with pytest.raises(BadRecord, match="bad.md"):
        read_record(tmp_path / "bad.md")


def test_next_id_counts_up_from_files_and_folders(tmp_path):
    assert next_id(tmp_path / "missing", "idea") == "idea-0001"
    (tmp_path / "idea-0007").mkdir()
    (tmp_path / "idea-0003").mkdir()
    (tmp_path / "exp-0002.md").write_text("", encoding="utf-8")
    (tmp_path / "notes.md").write_text("", encoding="utf-8")
    assert next_id(tmp_path, "idea") == "idea-0008"
    assert next_id(tmp_path, "exp") == "exp-0003"


def test_slug_is_ascii_short_and_windows_safe():
    s = slug("Ünïcode: Draft v2! — a very long title that keeps going and going")
    assert s.isascii() and len(s) <= 40 and s.startswith("unicode-draft-v2")
    assert slug("") == "untitled" and slug("CON") == "con-x"

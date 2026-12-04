"""The researcher's edits: reading status, kind, projects and dated notes."""
import pytest

from brutal_scholar.errors import UsageError


def test_set_status(make, store, fresh):
    entry = make()
    store.set_field(entry.id, "status", "Studied")
    got = fresh().get(entry.id)
    assert got.status == "studied" and got.touched


def test_setting_the_kind_confirms_it(make, store, fresh):
    entry = make(kind="reference", kind_confirmed=False)
    store.set_field(entry.slug, "kind", "own paper")
    got = fresh().get(entry.id)
    assert (got.kind, got.kind_confirmed, got.provenance["kind"]) == ("own-paper", True, "user")


def test_projects_are_added_once_and_removed(make, store, fresh):
    entry = make()
    store.set_field(entry.id, "project", "+savanna")
    store.set_field(entry.id, "project", "+Savanna")
    store.set_field(entry.id, "project", "collar hardware")
    assert fresh().get(entry.id).projects == ["savanna", "collar hardware"]
    store.set_field(entry.id, "project", "-SAVANNA")
    assert fresh().get(entry.id).projects == ["collar hardware"]


def test_a_note_is_appended_under_its_date(make, store, fresh):
    entry = make(body="What I wrote by hand.\n")
    store.add_note(entry.id, "The collars are cheaper than I thought.", day="2026-12-03")
    store.add_note(entry.id, "Fences matter more than rain.", day="2026-12-04")
    store.add_note(entry.id, "Ask about battery life.", day="2026-12-04")
    assert fresh().get(entry.id).body == (
        "What I wrote by hand.\n\n"
        "## 2026-12-03\n\nThe collars are cheaper than I thought.\n\n"
        "## 2026-12-04\n\nFences matter more than rain.\n\nAsk about battery life.\n")


@pytest.mark.parametrize("field, value", [
    ("status", "finished"), ("kind", "book"), ("project", "+"), ("project", "a|b"), ("project", "-never-added"),
    ("note", "   "), ("title", "A new title"),
])
def test_a_bad_edit_is_a_usage_error_with_a_fix_and_changes_nothing(make, store, paths, field, value):
    entry = make()
    before = (paths.library / entry.slug / "entry.md").read_bytes()
    with pytest.raises(UsageError) as exc:
        store.set_field(entry.id, field, value)
    assert exc.value.fix
    assert (paths.library / entry.slug / "entry.md").read_bytes() == before

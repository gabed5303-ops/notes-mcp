"""Unit tests for the SQLite data layer (no MCP involved)."""

import pytest

from notes_mcp.db import NoteNotFoundError, NotesDB


@pytest.fixture()
def db(tmp_path):
    d = NotesDB(tmp_path / "notes.db")
    yield d
    d.close()


def test_add_and_get_by_id(db):
    note = db.add_note("Groceries", "milk, eggs", ["errands"])
    assert note["id"] == 1
    assert note["title"] == "Groceries"
    assert note["tags"] == ["errands"]
    assert note["created_at"] == note["updated_at"]

    fetched = db.get_note(note_id=1)
    assert fetched == note


def test_get_by_title_case_insensitive(db):
    db.add_note("Reading List", "books")
    assert db.get_note(title="reading list")["title"] == "Reading List"


def test_get_by_title_unicode_case_insensitive(db):
    db.add_note("Über note", "non-ASCII title")
    assert db.get_note(title="über note")["title"] == "Über note"


def test_get_missing_raises(db):
    with pytest.raises(NoteNotFoundError):
        db.get_note(note_id=999)
    with pytest.raises(NoteNotFoundError):
        db.get_note(title="nope")


def test_get_requires_an_argument(db):
    with pytest.raises(ValueError):
        db.get_note()


def test_duplicate_titles_return_most_recent(db):
    first = db.add_note("Draft", "v1")
    db.add_note("Draft", "v2")
    db.update_note(first["id"], body="v1 edited")  # bump first's updated_at
    assert db.get_note(title="Draft")["body"] == "v1 edited"


def test_tags_deduplicated_and_trimmed(db):
    note = db.add_note("T", "b", ["Physics", " physics ", "", "math"])
    assert note["tags"] == ["math", "Physics"]  # sorted, case-insensitive dedupe


def test_tags_unicode_one_rule_for_dedup_and_search(db):
    # "Ä" and "ä" must be treated as the same tag by both the dedup rule
    # (Python casefold) and the search rule (name_key lookup).
    note = db.add_note("T", "b", ["Ä", "ä"])
    assert note["tags"] == ["Ä"]  # first-seen casing kept, duplicate dropped
    hits = db.search_notes(tag="ä")
    assert [h["id"] for h in hits] == [note["id"]]

    # A second note using the other casing reuses the same tag row.
    other = db.add_note("T2", "b2", ["ä"])
    assert {h["id"] for h in db.search_notes(tag="Ä")} == {note["id"], other["id"]}


def test_search_by_keyword_matches_title_and_body(db):
    db.add_note("Quantum ideas", "entanglement notes")
    db.add_note("Cooking", "quantum soup recipe")
    db.add_note("Unrelated", "nothing here")
    hits = db.search_notes(query="quantum")
    assert {h["title"] for h in hits} == {"Quantum ideas", "Cooking"}


def test_search_treats_wildcards_literally(db):
    db.add_note("Percent", "contains 100% literal")
    db.add_note("Other", "one hundred")
    hits = db.search_notes(query="100%")
    assert len(hits) == 1
    assert hits[0]["title"] == "Percent"


def test_search_is_unicode_case_insensitive(db):
    db.add_note("Über note", "wichtig")
    db.add_note("Body match", "das ist über wichtig")
    hits = db.search_notes(query="ÜBER")
    assert {h["title"] for h in hits} == {"Über note", "Body match"}


def test_search_results_ordered_by_recency(db):
    a = db.add_note("Alpha budget", "1")
    db.add_note("Beta budget", "2")
    db.add_note("Gamma budget", "3")
    db.update_note(a["id"], body="1 edited")  # oldest note becomes most recent
    hits = db.search_notes(query="budget")
    assert [h["title"] for h in hits] == ["Alpha budget", "Gamma budget", "Beta budget"]


def test_search_by_tag(db):
    db.add_note("A", "x", ["work"])
    db.add_note("B", "y", ["home"])
    hits = db.search_notes(tag="WORK")
    assert [h["title"] for h in hits] == ["A"]


def test_search_query_and_tag_combine_with_and(db):
    db.add_note("Plan A", "budget", ["work"])
    db.add_note("Plan B", "budget", ["home"])
    hits = db.search_notes(query="budget", tag="work")
    assert [h["title"] for h in hits] == ["Plan A"]


def test_search_requires_criteria(db):
    with pytest.raises(ValueError):
        db.search_notes()


def test_update_partial_fields(db):
    note = db.add_note("Old title", "old body", ["a"])
    updated = db.update_note(note["id"], body="new body")
    assert updated["title"] == "Old title"
    assert updated["body"] == "new body"
    assert updated["tags"] == ["a"]


def test_update_replaces_tags_and_clears_with_empty_list(db):
    note = db.add_note("N", "b", ["a", "b"])
    updated = db.update_note(note["id"], tags=["c"])
    assert updated["tags"] == ["c"]
    cleared = db.update_note(note["id"], tags=[])
    assert cleared["tags"] == []


def test_update_with_no_fields_is_a_noop(db):
    note = db.add_note("Same", "unchanged", ["keep"])
    result = db.update_note(note["id"])
    assert result == note  # including updated_at: no bump on a no-op


def test_update_missing_raises(db):
    with pytest.raises(NoteNotFoundError):
        db.update_note(42, title="x")


def test_delete_removes_note_and_orphan_tags(db):
    note = db.add_note("Gone", "soon", ["solo-tag"])
    keep = db.add_note("Stays", "here", ["shared"])
    db.delete_note(note["id"])
    with pytest.raises(NoteNotFoundError):
        db.get_note(note_id=note["id"])
    # orphaned tag was pruned; shared tag still resolves
    assert db.search_notes(tag="solo-tag") == []
    assert db.search_notes(tag="shared")[0]["id"] == keep["id"]


def test_delete_missing_raises(db):
    with pytest.raises(NoteNotFoundError):
        db.delete_note(999)


def test_list_recent_orders_by_update(db):
    a = db.add_note("First", "1")
    db.add_note("Second", "2")
    db.update_note(a["id"], body="1 edited")
    recent = db.list_recent(limit=10)
    assert [n["title"] for n in recent] == ["First", "Second"]


def test_list_recent_respects_limit(db):
    for i in range(5):
        db.add_note(f"Note {i}", "b")
    assert len(db.list_recent(limit=3)) == 3


def test_persistence_across_connections(tmp_path):
    path = tmp_path / "notes.db"
    db1 = NotesDB(path)
    db1.add_note("Durable", "survives reconnect", ["persist"])
    db1.close()

    db2 = NotesDB(path)
    note = db2.get_note(title="Durable")
    assert note["tags"] == ["persist"]
    db2.close()

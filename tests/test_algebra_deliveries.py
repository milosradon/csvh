import random

import pytest

from csvh.algebra import (ALL_KEYS, LISTED_KEYS, ApplyStats, ChangeSetError, DeliveryRecord,
                          KeyCollector, Provenance, Schema, SchemaError, apply_changeset,
                          canonicalize, diff_rows, effective_changeset, make_record,
                          make_snapshot_record, read_changeset, read_snapshot,
                          rebuild_delivered, record_name)

S = Schema.of(["id", "name", "age"], ["id"])          # columns: age, id, name
TABLE = [("10", "1", "a"), ("20", "2", "b"), ("30", "3", "c")]
PROV = Provenance("3fa9c1" + "0" * 58, "supplier.csv", "2026-12-12T15:30:00Z", "")


def apply(header, rows, forced_op=None, table=TABLE, **kw):
    cs = read_changeset(S, tuple(header), rows, forced_op=forced_op, **kw)
    stats, keys = ApplyStats(), KeyCollector()
    result = list(apply_changeset(table, cs, stats=stats, on_key=keys))
    return result, cs, stats, keys


# ---- change sets ---------------------------------------------------------------

def test_upsert_mixed_columns_and_order():
    result, _, stats, _ = apply(("name", "id"), [("B", "2"), ("e", "5")], "upsert")
    assert result == [("10", "1", "a"), ("20", "2", "B"), ("30", "3", "c"), ("", "5", "e")]
    assert str(stats.summary) == "+1 -0 ~1"


def test_apply_with_op_column():
    result, _, stats, _ = apply(("id", "age", "_op"),
                                [("3", "", "delete"), ("1", "11", "update"), ("4", "40", "")])
    assert result == [("11", "1", "a"), ("20", "2", "b"), ("40", "4", "")]
    assert stats.ops_seen == {"delete", "update", "upsert"}


@pytest.mark.parametrize("op,rows,msg", [
    ("insert", [("1", "x")], r"insert: key already exists \(id=1\)"),
    ("update", [("9", "x")], r"update: no row with key \(id=9\)"),
    ("delete", [("9", "")], r"delete: no row with key \(id=9\)"),
])
def test_strict_operations(op, rows, msg):
    with pytest.raises(ChangeSetError, match=msg):
        apply(("id", "name"), rows, op)


def test_changeset_validation():
    with pytest.raises(ChangeSetError, match="only allowed with apply"):
        apply(("id", "_op"), [], "insert")
    with pytest.raises(ChangeSetError, match="unknown column"):
        apply(("id", "zzz"), [], "upsert")
    with pytest.raises(ChangeSetError, match="key column"):
        apply(("name",), [], "upsert")
    with pytest.raises(ChangeSetError, match="duplicate key"):
        apply(("id", "name"), [("1", "x"), ("1", "y")], "upsert")
    with pytest.raises(ChangeSetError, match="unknown _op 'merge'"):
        apply(("id", "_op"), [("1", "merge")])
    with pytest.raises(SchemaError, match="needs a table with key"):
        read_changeset(Schema.of(["a"]), ("a",), [])


def test_large_changeset_is_sorted_externally():
    rows = [(str(i), f"n{i}") for i in range(500, 0, -1)]
    result, *_ = apply(("id", "name"), rows, "upsert", table=[], max_in_memory=17)
    assert [r[1] for r in result] == sorted(str(i) for i in range(1, 501))


def test_snapshot():
    rows = list(read_snapshot(S, ("name", "age", "id"), [("x", "1", "9"), ("a", "10", "1")]))
    assert rows == [("10", "1", "a"), ("1", "9", "x")]
    with pytest.raises(ChangeSetError, match="must not have"):
        read_snapshot(S, ("age", "id", "name", "_op"), [])
    with pytest.raises(SchemaError, match="missing column"):
        list(read_snapshot(S, ("id", "name"), []))


def test_effective_changeset_reapplies_to_end_state():
    rnd = random.Random(7)
    for _ in range(30):
        def state():
            ids = rnd.sample(range(40), rnd.randint(0, 25))
            return list(canonicalize(S, S.columns, [(str(rnd.randint(0, 3)), str(i),
                                                     rnd.choice("abc")) for i in ids]))
        a, b = state(), state()
        header, rows = effective_changeset(S, diff_rows(S, a, b))
        cs = read_changeset(S, header, list(rows))
        assert list(apply_changeset(a, cs)) == b


# ---- delivery records ------------------------------------------------------------

def test_record_name():
    assert record_name(PROV) == "20261212T153000Z-3fa9c1-supplier"
    assert record_name(Provenance("ab" * 32, "stdin", "2026-01-02T03:04:05Z", "Q4 prices!")) \
        == "20260102T030405Z-ababab-Q4-prices"


def test_full_copy_needs_no_keys_file():
    full = [(r[1], r[2], r[0]) for r in TABLE]           # id, name, age
    result, cs, stats, keys = apply(("id", "name", "age"), full, "upsert")
    assert stats.summary.empty
    rec, keys_file = make_record("upsert", cs, stats, PROV, keys)
    assert rec.keys == ALL_KEYS and keys_file is None and rec.op == "upsert"
    header, rows = rebuild_delivered(S, rec, result)
    assert header == ("age", "id", "name") and list(rows) == TABLE


def test_partial_mixed_delivery_rebuilds_exactly():
    delivered = [("2", "20", "update"), ("3", "", "delete"), ("4", "40", "insert"),
                 ("1", "10", "upsert")]                     # includes a no-op upsert
    header_in = ("id", "age", "_op")
    result, cs, stats, keys = apply(header_in, delivered)
    rec, keys_file = make_record("apply", cs, stats, PROV, keys)
    assert rec.keys == LISTED_KEYS and rec.op is None and rec.had_op_column
    assert keys_file[0] == ("id", "_op")

    rec2 = DeliveryRecord.from_json(rec.to_json())          # json round trip
    assert rec2 == rec
    header, rows = rebuild_delivered(S, rec2, result, keys_file)
    assert header == ("age", "id", "_op")
    assert list(rows) == [("10", "1", "upsert"), ("20", "2", "update"), ("", "3", "delete"),
                          ("40", "4", "insert")]


def test_rebuild_detects_mismatch():
    result, cs, stats, keys = apply(("id", "_op"), [("3", "delete")])
    rec, keys_file = make_record("apply", cs, stats, PROV, keys)
    with pytest.raises(SchemaError, match="still in the table"):
        list(rebuild_delivered(S, rec, TABLE, keys_file)[1])


def test_snapshot_record():
    rec = make_snapshot_record(PROV)
    assert DeliveryRecord.from_json(rec.to_json()) == rec
    assert rec.to_json().keys() == {"format", "command", "provenance"}
    assert list(rebuild_delivered(S, rec, TABLE)[1]) == TABLE

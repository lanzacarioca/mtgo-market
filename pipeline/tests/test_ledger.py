"""Unit tests for the purchase ledger (FIFO cost basis) and the MTGO .dek parser. No AWS calls:
boto3 clients are created at import time but never used here."""
import os
import sys

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("USER_TABLE", "test")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lambdas", "user"))

import pytest  # noqa: E402

from collection import read_dek  # noqa: E402
from ledger import positions  # noqa: E402


def lot(sk, qty, price, status="paid", catid=100):
    return {"SK": sk, "catid": catid, "qty": qty, "price": price, "status": status}


def test_average_cost_of_open_lots():
    pos, realized = positions([lot("2026-01-01#1", 2, 10.0), lot("2026-01-02#1", 2, 20.0)])
    assert pos[100]["qty"] == 4
    assert pos[100]["avg"] == pytest.approx(15.0)
    assert realized == 0


def test_sale_consumes_oldest_lots_first():
    pos, realized = positions([
        lot("2026-01-01#1", 2, 10.0),
        lot("2026-01-02#1", 2, 20.0),
        lot("2026-01-03#1", -3, 30.0, "sold"),   # sells both 10s and one 20
    ])
    assert realized == pytest.approx(2 * 20 + 1 * 10)
    assert pos[100]["qty"] == 1
    assert pos[100]["avg"] == pytest.approx(20.0)


def test_lots_are_processed_in_time_order_not_list_order():
    pos, realized = positions([lot("2026-01-03#1", -1, 30.0, "sold"), lot("2026-01-01#1", 1, 10.0)])
    assert realized == pytest.approx(20.0)
    assert 100 not in pos                      # nothing left open


def test_pending_lots_are_ignored_until_the_upload_shows_them():
    pos, _ = positions([lot("2026-01-01#1", 1, 10.0), lot("2026-01-02#1", 5, 1.0, "pending")])
    assert pos[100]["qty"] == 1


def test_unpriced_copies_are_counted_but_left_out_of_the_cost():
    pos, _ = positions([lot("2026-01-01#1", 1, 10.0), lot("2026-01-02#1", 1, None, "opening")])
    p = pos[100]
    assert (p["qty"], p["known_qty"], p["avg"], p["unknown"]) == (2, 1, 10.0, True)


def test_estimated_flag():
    pos, _ = positions([lot("2026-01-01#1", 1, 10.0, "estimated")])
    assert pos[100]["estimated"] is True


def test_read_dek_sums_main_deck_and_sideboard():
    dek = b"""<?xml version="1.0" encoding="utf-8"?>
    <Deck><Cards CatID="100" Quantity="3" Sideboard="false" Name="Force of Will" />
      <Cards CatID="100" Quantity="1" Sideboard="true" Name="Force of Will" />
      <Cards CatID="200" Quantity="4" Sideboard="false" Name="Brainstorm" /></Deck>"""
    assert read_dek(dek) == {100: (4, "Force of Will"), 200: (4, "Brainstorm")}

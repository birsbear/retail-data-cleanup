import pandas as pd
import pytest

from clean import build_tables, clean, quality_report
from load_neo4j import build_rows

T = pd.Timestamp("2011-01-05 10:00")
COLS = ["InvoiceNo", "StockCode", "Description", "Quantity", "InvoiceDate", "UnitPrice", "CustomerID", "Country"]
ROWS = [
    ("1", "85123a", " RED  MUG ", 2, T, 3.0, 10.0, "EIRE"),
    ("1", "85123a", " RED  MUG ", 2, T, 3.0, 10.0, "EIRE"),       # duplicate
    ("2", "85123A", "RED MUG", 1, T, 3.0, None, "RSA"),           # same product, other case, no customer
    ("C3", "85123A", "RED MUG", -1, T, 3.0, 10.0, "EIRE"),        # return
    ("4", "85123A", "damaged", -5, T, 0.0, None, "United Kingdom"),
    ("5", "85123A", None, 1, T, 0.0, 10.0, "EIRE"),               # free item
    ("6", "POST", "POSTAGE", 1, T, 18.0, 10.0, "EIRE"),
    ("C7", "m", "Manual", -1, T, 9.0, 10.0, "EIRE"),
    ("8", "gift_0001_20", "Voucher", 1, T, 20.0, None, "United Kingdom"),
]


@pytest.fixture
def raw():
    return pd.DataFrame(ROWS, columns=COLS)


def test_categories(raw):
    assert clean(raw)["category"].tolist() == [
        "sale", "duplicate", "sale", "return", "stock_adjustment", "free_item", "non_product", "non_product", "non_product"]


def test_standardizes_values_and_ignores_stock_notes_as_names(raw):
    df = clean(raw)
    assert set(df["product_name"][:6]) == {"RED MUG"}
    assert df["country"][0] == "Ireland"
    assert pd.isna(df["customer_id"][2])
    assert df["source_row"][0] == 2


def test_reconciles_with_raw(raw):
    rec, _ = quality_report(raw, clean(raw))
    assert rec["rows"].iloc[-1] == len(raw)
    assert rec["value_gbp"][:-1].sum() == pytest.approx((raw["Quantity"] * raw["UnitPrice"]).sum())


def test_reconciliation_detects_lost_rows(raw):
    with pytest.raises(ValueError):
        quality_report(raw, clean(raw).iloc[:-1])


def test_net_sales(raw):
    p = build_tables(clean(raw))["products"].iloc[0]
    assert (p["sales"], p["returns"], p["net_sales"]) == (9.0, 3.0, 6.0)


def test_sheet_totals_agree_when_an_item_only_has_returns(raw):
    extra = pd.DataFrame([("C9", "22222", "OLD ITEM", -1, T, 5.0, 99.0, "France")], columns=COLS)
    t = build_tables(clean(pd.concat([raw, extra], ignore_index=True)))
    assert t["products"]["net_sales"].sum() == t["monthly"]["net_sales"].sum() == 1.0
    assert 99 in t["customers"]["customer_id"].tolist()


def test_graph_rows(raw):
    df = clean(raw)
    rows = build_rows(df[df["category"] == "sale"], df[df["category"] != "sale"])
    assert len(rows["products"]) == 1 and len(rows["customers"]) == 1
    assert [o["customer"] for o in rows["orders"]] == [10, None]
    assert rows["returns"] == [{"customer": 10, "code": "85123A", "quantity": 1, "value": 3.0}]

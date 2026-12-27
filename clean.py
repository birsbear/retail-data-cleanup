"""Clean the UCI Online Retail export and write a report workbook plus clean CSV files.

Every raw row ends up in exactly one category, so nothing disappears silently.
Usage: python clean.py "Online Retail.xlsx" --out output
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

SERVICE_CODES = {"POST", "DOT", "M", "C2", "D", "S", "BANK CHARGES", "AMAZONFEE", "CRUK", "B"}
COUNTRY_NAMES = {"EIRE": "Ireland", "RSA": "South Africa", "USA": "United States"}
CATEGORIES = {
    "sale": "Product sold at a price above zero",
    "return": "Cancelled product line (invoice starts with C)",
    "non_product": "Postage, fees, discounts, manual entries, gift vouchers",
    "free_item": "Zero price, known customer",
    "stock_adjustment": "Zero price, no customer (damages, stock counts, notes)",
    "duplicate": "Exact repeat of an earlier row",
}


def _most_common(s: pd.Series):
    m = s.mode()
    return m.iloc[0] if len(m) else None


def clean(raw: pd.DataFrame) -> pd.DataFrame:
    """Returns all raw rows, standardized, with a `category` column."""
    df = pd.DataFrame({
        "source_row": range(2, len(raw) + 2),  # row number in the original Excel sheet
        "invoice": raw["InvoiceNo"].astype(str).str.strip().str.upper(),
        "stock_code": raw["StockCode"].astype(str).str.strip().str.upper(),
        "description": raw["Description"].str.replace(r"\s+", " ", regex=True).str.strip(),
        "quantity": raw["Quantity"],
        "invoice_date": raw["InvoiceDate"],
        "unit_price": raw["UnitPrice"],
        "customer_id": raw["CustomerID"].astype("Int64"),
        "country": raw["Country"].str.strip().replace(COUNTRY_NAMES),
    })
    df["line_total"] = (df["quantity"] * df["unit_price"]).round(2)

    service = df["stock_code"].isin(SERVICE_CODES) | df["stock_code"].str.startswith("GIFT_")
    zero = df["unit_price"] == 0
    df["category"] = "sale"
    df.loc[df["invoice"].str.startswith("C"), "category"] = "return"
    df.loc[zero & df["customer_id"].notna(), "category"] = "free_item"
    df.loc[zero & df["customer_id"].isna(), "category"] = "stock_adjustment"
    df.loc[service, "category"] = "non_product"
    df.loc[raw.duplicated().to_numpy(), "category"] = "duplicate"

    # One name per product: the most common one on real sales, so that stock notes
    # such as "damaged" never become a product name.
    names = df[df["category"] == "sale"].groupby("stock_code")["description"].agg(_most_common)
    df["product_name"] = df["stock_code"].map(names).fillna(df["description"])
    return df


def build_tables(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    sales, returns = df[df["category"] == "sale"], df[df["category"] == "return"]

    both = pd.concat([sales, returns])

    def summarize(key: str) -> pd.DataFrame:
        t = sales.groupby(key).agg(orders=("invoice", "nunique"), units_sold=("quantity", "sum"),
                                   sales=("line_total", "sum"))
        # Include products and customers that only have returns (bought before the export
        # starts), so that the totals of every sheet agree.
        t = t.reindex(pd.Index(both[key].dropna().unique(), name=key), fill_value=0)
        t["returns"] = (-returns.groupby(key)["line_total"].sum()).reindex(t.index, fill_value=0)
        t["net_sales"] = t["sales"] - t["returns"]
        return t.round(2)

    products = summarize("stock_code")
    products.insert(0, "product_name", both.groupby("stock_code")["product_name"].first())
    customers = summarize("customer_id")
    customers.insert(0, "country", both.groupby("customer_id")["country"].agg(_most_common))
    customers["last_order"] = sales.groupby("customer_id")["invoice_date"].max().dt.normalize()

    months = sorted(df["invoice_date"].dt.to_period("M").unique())
    by_month = lambda d: d.groupby(d["invoice_date"].dt.to_period("M"))["line_total"].sum().reindex(months, fill_value=0)
    monthly = pd.DataFrame({"sales": by_month(sales), "returns": -by_month(returns)})
    monthly["net_sales"] = monthly["sales"] - monthly["returns"]
    monthly = monthly.round(2)
    monthly.index = monthly.index.astype(str)
    monthly.index.name = "month"

    return {
        "monthly": monthly.reset_index(),
        "products": products.sort_values("net_sales", ascending=False).reset_index(),
        "customers": customers.sort_values("net_sales", ascending=False).reset_index(),
    }


def quality_report(raw: pd.DataFrame, df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(row and value reconciliation, list of issues found and how they were handled)"""
    g = df.groupby("category")["line_total"].agg(["size", "sum"]).reindex(CATEGORIES, fill_value=0)
    rec = pd.DataFrame({"category": g.index, "meaning": list(CATEGORIES.values()),
                        "rows": g["size"].to_numpy(), "value_gbp": g["sum"].round(2).to_numpy()})
    raw_total = round(float((raw["Quantity"] * raw["UnitPrice"]).round(2).sum()), 2)
    if rec["rows"].sum() != len(raw) or abs(rec["value_gbp"].sum() - raw_total) > 0.05:
        raise ValueError("Reconciliation failed: categories do not add up to the raw file")
    rec.loc[len(rec)] = ["TOTAL (matches raw file)", "", len(raw), raw_total]

    code = raw["StockCode"].astype(str).str.strip()
    text = raw["Description"].dropna()
    priced = raw[raw["UnitPrice"] > 0]
    tidy = priced["Description"].str.replace(r"\s+", " ", regex=True).str.strip()
    multi_name = int((tidy.groupby(code.str.upper()).nunique() > 1).sum())
    multi_country = int((raw.groupby("CustomerID")["Country"].nunique() > 1).sum())
    issues = pd.DataFrame([
        ("Exact duplicate rows", int(raw.duplicated().sum()), "Kept the first, moved repeats out of sales. Confirm with the data owner: some may be genuine repeat lines."),
        ("Rows without a customer ID", int(raw["CustomerID"].isna().sum()), "Kept in sales, left blank. Not guessed. Excluded from the customer table."),
        ("Rows without a description", int(raw["Description"].isna().sum()), "Filled from the same product's sales where one exists."),
        ("Descriptions with extra spaces", int((text != text.str.replace(r"\s+", " ", regex=True).str.strip()).sum()), "Trimmed."),
        ("Product codes differing only by upper/lower case", int(code.nunique() - code.str.upper().nunique()), "Merged into one code."),
        ("Products with more than one name", multi_name, "Used the most common name on sales."),
        ("Rows with a zero price", int((raw["UnitPrice"] == 0).sum()), "Moved out of sales into free items, stock adjustments or non-product lines."),
        ("Rows with a negative price", int((raw["UnitPrice"] < 0).sum()), "Bad debt adjustments, moved to non-product lines."),
        ("Customers listed in more than one country", multi_country, "Used the most common country in the customer table. Transactions are unchanged."),
        ("Rows with country 'Unspecified'", int((raw["Country"] == "Unspecified").sum()), "Left as is. Not guessed."),
    ], columns=["issue", "count", "how_it_was_handled"])
    return rec, issues


def write_workbook(path: Path, tables: dict, rec: pd.DataFrame, issues: pd.DataFrame, returns: pd.DataFrame) -> None:
    title = lambda c: c.replace("_", " ").capitalize().replace("gbp", "(GBP)").replace(" id", " ID")
    money = {"sales", "returns", "net_sales", "value_gbp", "line_total", "unit_price"}
    with pd.ExcelWriter(path, engine="xlsxwriter", datetime_format="yyyy-mm-dd") as xw:
        wb = xw.book
        head = wb.add_format({"bold": True, "bg_color": "#1F3A5F", "font_color": "white", "valign": "vcenter"})
        h1 = wb.add_format({"bold": True, "font_size": 16})
        h2 = wb.add_format({"bold": True, "font_size": 12})
        gbp, num = wb.add_format({"num_format": "#,##0.00"}), wb.add_format({"num_format": "#,##0"})

        def sheet(name: str, t: pd.DataFrame, row: int = 0, table: bool = True):
            t.to_excel(xw, sheet_name=name, index=False, startrow=row)
            ws = xw.sheets[name]
            for i, c in enumerate(t.columns):
                ws.write(row, i, title(c), head)
                width = max(len(title(c)) + 4, min(70, int(t[c].astype(str).str.len().quantile(0.98)) + 2))
                fmt = gbp if c in money else num if t[c].dtype.kind == "i" and not c.endswith(("id", "row")) else None
                ws.set_column(i, i, width, fmt)
            if table:
                ws.freeze_panes(row + 1, 0)
                ws.autofilter(row, 0, row + len(t), len(t.columns) - 1)
            return ws

        ws = sheet("Summary", tables["monthly"], row=4, table=False)
        ws.write(0, 0, "Online retail: cleaned sales summary", h1)
        ws.write(1, 0, "Values in GBP. Products only: postage, fees and vouchers are excluded. "
                       "December 2011 is incomplete (data ends 9 December).")
        ws.write(3, 0, "Monthly sales", h2)
        n = len(tables["monthly"])
        chart = wb.add_chart({"type": "column"})
        chart.add_series({"name": "Net sales", "categories": ["Summary", 5, 0, 4 + n, 0],
                          "values": ["Summary", 5, 3, 4 + n, 3], "fill": {"color": "#2A78D6"}, "gap": 60})
        chart.set_title({"name": "Net product sales by month (GBP)", "name_font": {"size": 12}})
        chart.set_legend({"none": True})
        chart.set_y_axis({"num_format": "#,##0", "major_gridlines": {"visible": True, "line": {"color": "#E1E0D9"}}})
        chart.set_size({"width": 720, "height": 340})
        ws.insert_chart(3, 5, chart)

        sheet("Products", tables["products"])
        sheet("Customers", tables["customers"])
        sheet("Returns", returns[["source_row", "invoice", "invoice_date", "stock_code", "product_name",
                                  "quantity", "unit_price", "line_total", "customer_id", "country"]])
        sheet("Row reconciliation", rec, table=False)
        sheet("Issues found", issues, table=False)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", type=Path)
    ap.add_argument("--out", type=Path, default=Path("output"))
    a = ap.parse_args()
    raw = pd.read_excel(a.source, dtype={"InvoiceNo": str, "StockCode": str, "Description": str})
    df = clean(raw)
    rec, issues = quality_report(raw, df)
    a.out.mkdir(parents=True, exist_ok=True)
    df[df["category"] == "sale"].drop(columns=["description", "category"]).to_csv(a.out / "sales_clean.csv", index=False, encoding="utf-8-sig")
    df[df["category"] != "sale"].to_csv(a.out / "removed_from_sales.csv", index=False, encoding="utf-8-sig")
    write_workbook(a.out / "retail_report.xlsx", build_tables(df), rec, issues, df[df["category"] == "return"])
    print(rec.to_string(index=False), "\n")
    print(issues[["issue", "count"]].to_string(index=False))


if __name__ == "__main__":
    main()

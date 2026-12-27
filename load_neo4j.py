"""Load the cleaned CSV files into Neo4j and check that the graph matches them.

(:Customer)-[:PLACED]->(:Order)-[:CONTAINS {quantity, sales}]->(:Product)
(:Customer)-[:RETURNED {quantity, value}]->(:Product)
(:Customer)-[:LOCATED_IN]->(:Country)

Uses MERGE, so running it twice does not create duplicates.
Connection: NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD environment variables.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

import pandas as pd
from neo4j import GraphDatabase

KEYS = {"Customer": "id", "Order": "id", "Product": "code", "Country": "name"}
QUERIES = {
    "countries": "UNWIND $rows AS r MERGE (:Country {name: r.name})",
    "products": "UNWIND $rows AS r MERGE (p:Product {code: r.code}) SET p.name = r.name",
    "customers": """UNWIND $rows AS r MERGE (c:Customer {id: r.id})
                    WITH c, r MATCH (k:Country {name: r.country}) MERGE (c)-[:LOCATED_IN]->(k)""",
    "orders": """UNWIND $rows AS r MERGE (o:Order {id: r.id}) SET o.date = datetime(r.date), o.country = r.country
                 WITH o, r WHERE r.customer IS NOT NULL
                 MATCH (c:Customer {id: r.customer}) MERGE (c)-[:PLACED]->(o)""",
    "lines": """UNWIND $rows AS r MATCH (o:Order {id: r.order}) MATCH (p:Product {code: r.code})
                MERGE (o)-[x:CONTAINS]->(p) SET x.quantity = r.quantity, x.sales = r.sales""",
    "returns": """UNWIND $rows AS r MATCH (c:Customer {id: r.customer}) MATCH (p:Product {code: r.code})
                  MERGE (c)-[x:RETURNED]->(p) SET x.quantity = r.quantity, x.value = r.value""",
}


def build_rows(sales: pd.DataFrame, removed: pd.DataFrame) -> dict[str, list[dict]]:
    returns = removed[(removed["category"] == "return") & removed["customer_id"].notna()]
    both = pd.concat([sales, returns])
    known = both[both["customer_id"].notna()]
    customers = known.groupby("customer_id")["country"].agg(lambda s: s.mode().iloc[0])
    orders = sales.groupby("invoice").agg(date=("invoice_date", "min"), customer=("customer_id", "first"), country=("country", "first"))
    lines = sales.groupby(["invoice", "stock_code"], as_index=False)[["quantity", "line_total"]].sum()
    ret = returns.groupby(["customer_id", "stock_code"], as_index=False)[["quantity", "line_total"]].sum()
    return {
        "countries": [{"name": c} for c in sorted(set(customers))],
        "products": [{"code": c, "name": n} for c, n in both.groupby("stock_code")["product_name"].first().items()],
        "customers": [{"id": int(i), "country": c} for i, c in customers.items()],
        "orders": [{"id": r.Index, "date": r.date.isoformat(), "country": r.country,
                    "customer": None if pd.isna(r.customer) else int(r.customer)} for r in orders.itertuples()],
        "lines": [{"order": o, "code": c, "quantity": int(q), "sales": round(float(s), 2)}
                  for o, c, q, s in lines.itertuples(index=False)],
        "returns": [{"customer": int(i), "code": c, "quantity": -int(q), "value": round(-float(v), 2)}
                    for i, c, q, v in ret.itertuples(index=False)],
    }


def verify(session, rows: dict) -> list[tuple[str, float, float]]:
    """(check, expected from CSV, actual in Neo4j)"""
    one = lambda q: session.run(q).single()[0]
    return [
        ("Customer nodes", len(rows["customers"]), one("MATCH (n:Customer) RETURN count(n)")),
        ("Order nodes", len(rows["orders"]), one("MATCH (n:Order) RETURN count(n)")),
        ("Product nodes", len(rows["products"]), one("MATCH (n:Product) RETURN count(n)")),
        ("Country nodes", len(rows["countries"]), one("MATCH (n:Country) RETURN count(n)")),
        ("PLACED", sum(r["customer"] is not None for r in rows["orders"]), one("MATCH ()-[r:PLACED]->() RETURN count(r)")),
        ("CONTAINS", len(rows["lines"]), one("MATCH ()-[r:CONTAINS]->() RETURN count(r)")),
        ("RETURNED", len(rows["returns"]), one("MATCH ()-[r:RETURNED]->() RETURN count(r)")),
        ("Total sales (GBP)", round(sum(r["sales"] for r in rows["lines"]), 2),
         round(one("MATCH ()-[r:CONTAINS]->() RETURN sum(r.sales)"), 2)),
    ]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", type=Path, default=Path("output"))
    a = ap.parse_args()
    opts = {"parse_dates": ["invoice_date"], "dtype": {"invoice": str, "stock_code": str, "customer_id": "Int64"}}
    rows = build_rows(pd.read_csv(a.data / "sales_clean.csv", **opts), pd.read_csv(a.data / "removed_from_sales.csv", **opts))

    auth = (os.getenv("NEO4J_USER", "neo4j"), os.environ["NEO4J_PASSWORD"])
    with GraphDatabase.driver(os.getenv("NEO4J_URI", "bolt://localhost:7687"), auth=auth) as driver, driver.session() as s:
        for label, key in KEYS.items():
            s.run(f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{label}) REQUIRE n.{key} IS UNIQUE").consume()
        for name, query in QUERIES.items():
            for i in range(0, len(rows[name]), 10_000):
                s.execute_write(lambda tx, batch: tx.run(query, rows=batch).consume(), rows[name][i:i + 10_000])
            print(f"loaded {name}: {len(rows[name]):,}")
        checks = verify(s, rows)
    for name, want, got in checks:
        print(f"{'OK  ' if abs(want - got) < 0.05 else 'FAIL'} {name}: CSV {want:,} / Neo4j {got:,}")
    if any(abs(w - g) >= 0.05 for _, w, g in checks):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

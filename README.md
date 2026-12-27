# From a messy retail export to a clean Excel report and a Neo4j graph

A sample project on public data. It takes 541,909 rows of raw online shop transactions and turns them into a checked Excel report, clean CSV files and a knowledge graph.

![Before and after](docs/cover.png)

## What was wrong with the data

| Issue | Count | What I did |
|---|---|---|
| Exact duplicate rows | 5,268 | Kept the first, moved repeats out of sales |
| Rows without a customer ID | 135,080 | Kept in sales, left blank, not guessed |
| Descriptions with extra spaces | 128,367 | Trimmed |
| Zero-price rows (damages, stock counts, free items) | 2,515 | Separated from sales |
| Products with more than one name | 207 | One name per product |
| Extra product codes caused by upper/lower case | 112 | Merged |

Postage, bank fees, discounts and manual entries were also mixed in with product sales. They are now separate.

## What you get

- **`retail_report.xlsx`**: monthly summary with chart, products, customers, returns, and a list of every issue and how it was handled
- **`sales_clean.csv`**: 522,540 product sales, each with its row number in the original file
- **`removed_from_sales.csv`**: every other row, with the reason it was separated
- **Neo4j graph**: 27,985 nodes, with questions answered in [`queries.cypher`](queries.cypher)

## How the result is checked

- Every raw row is in exactly one category. Rows and value add up to the original file, or the script stops.
- Product, customer and monthly totals agree.
- After loading, node counts, relationship counts and total sales in Neo4j are compared with the CSV files.

## Questions the graph answers

- Which products are bought together? Green and Roses Regency teacups appear together in 767 orders.
- What could we suggest to a customer, based on similar customers?
- Which products do the most customers return? The Regency 3-tier cakestand, returned by 116 customers.

## Decisions to confirm with a data owner

- Identical rows are treated as duplicates. Some could be genuine repeat lines. They are worth £21,740.98 in total.
- Returns count in the month they were made, not the month of the original sale.
- December 2011 is incomplete. The data ends on 9 December.

## Run it

Needs [uv](https://docs.astral.sh/uv/) and Docker. Download the [dataset](https://archive.ics.uci.edu/dataset/352/online+retail) first. Commands are for Bash.

```bash
uv sync
uv run python clean.py "Online Retail.xlsx"
uv run pytest

export NEO4J_PASSWORD=choose-a-password
docker run -d --name retail-neo4j -p 127.0.0.1:7474:7474 -p 127.0.0.1:7687:7687 -e NEO4J_AUTH=neo4j/$NEO4J_PASSWORD neo4j:5-community
uv run python load_neo4j.py   # wait about 30 seconds for Neo4j to start
```

## Data source

Chen, D. (2015). *Online Retail* [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C5BW33. Licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The data was cleaned and restructured for this project.

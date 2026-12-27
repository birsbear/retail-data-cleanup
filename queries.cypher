// 1. Products most often bought together
MATCH (p:Product)<-[:CONTAINS]-(o:Order)
WITH p, count(o) AS orders ORDER BY orders DESC LIMIT 150
WITH collect(p) AS top
UNWIND top AS a
MATCH (a)<-[:CONTAINS]-(o:Order)-[:CONTAINS]->(b:Product)
WHERE b IN top AND a.code < b.code
RETURN a.name AS product, b.name AS bought_with, count(o) AS orders
ORDER BY orders DESC LIMIT 10;

// 2. Suggestions for one customer: what similar customers buy that they have not bought
MATCH (c:Customer {id: 12347})-[:PLACED]->(:Order)-[:CONTAINS]->(p:Product)
WITH c, collect(DISTINCT p) AS mine
UNWIND mine AS p
MATCH (p)<-[:CONTAINS]-(:Order)<-[:PLACED]-(other:Customer)
WHERE other <> c
WITH mine, other, count(DISTINCT p) AS shared ORDER BY shared DESC LIMIT 25
MATCH (other)-[:PLACED]->(:Order)-[:CONTAINS]->(rec:Product)
WHERE NOT rec IN mine
RETURN rec.name AS suggestion, count(DISTINCT other) AS similar_customers
ORDER BY similar_customers DESC, suggestion LIMIT 10;

// 3. Products returned by the most customers
MATCH (c:Customer)-[r:RETURNED]->(p:Product)
RETURN p.name AS product, count(c) AS customers, sum(r.quantity) AS units, round(sum(r.value), 2) AS value_gbp
ORDER BY customers DESC LIMIT 10;

// 4. Sales by customer country, outside the UK
MATCH (k:Country)<-[:LOCATED_IN]-(c:Customer)-[:PLACED]->(o:Order)-[x:CONTAINS]->()
WHERE k.name <> 'United Kingdom'
RETURN k.name AS country, count(DISTINCT c) AS customers, count(DISTINCT o) AS orders, round(sum(x.sales), 2) AS sales_gbp
ORDER BY sales_gbp DESC LIMIT 10;

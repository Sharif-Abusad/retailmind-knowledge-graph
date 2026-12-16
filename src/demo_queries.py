"""
demo_queries.py - STEP 4: answer real business questions with Cypher.

Run all:        .venv/Scripts/python.exe src/demo_queries.py
Run just one:   .venv/Scripts/python.exe src/demo_queries.py 3

CYPHER IN 60 SECONDS (everything these queries use)
    MATCH (a:Label {prop: value})-[:REL]->(b)   find a pattern; () = node, [] = relationship
    OPTIONAL MATCH ...                          like MATCH, but keep the row even if nothing is found
    WHERE ...                                   filter
    WITH ...                                    "pipe" results into the next part of the query
    count(), sum(), collect()                   aggregate: group rows (like GROUP BY in SQL)
    RETURN ... ORDER BY ...                     what to output, and in which order
    CASE WHEN x THEN y ELSE z END               if/else inside a query
    // text                                     a comment

EACH QUESTION SHOWS THE DATA -> INFORMATION -> KNOWLEDGE JUMP:
    the answer is never in one table. It needs several hops across
    several source systems, plus a business rule read from the graph itself.
"""

import sys

from config import get_neo4j_driver

QUESTIONS = [
    # ------------------------------------------------------------------
    {
        "title": "Q1. Which products are at risk of stocking out, and why?",
        "hops": "Store -STOCKS-> Product -SUPPLIED_BY-> Supplier <-FROM- Shipment  + BusinessRule",
        "queries": [("Low-stock items, judged by rule BR-STOCK-RISK", """
            // 1) Read the threshold from the graph (the rule is DATA, not hard-coded)
            MATCH (rule:BusinessRule {ruleId: 'BR-SUPPLIER-RELIABILITY'})

            // 2) Find every product whose stock is below its reorder level
            MATCH (st:Store)-[k:STOCKS]->(p:Product)-[:SUPPLIED_BY]->(s:Supplier)
            WHERE k.qty < k.reorderLevel

            // 3) Compute the supplier's on-time rate from its shipments
            //    (calculated, not stored, so it's always fresh: ontology Decision 5)
            MATCH (sh:Shipment)-[:FROM]->(s)
            WITH rule, st, k, p, s,
                 toFloat(sum(CASE WHEN sh.delayDays = 0 THEN 1 ELSE 0 END)) / count(sh) AS onTime

            // 4) Look for substitutes we could offer instead
            OPTIONAL MATCH (alt:Product)-[:SUBSTITUTE_FOR]->(p)

            // 5) Apply the rule: low stock AND unreliable supplier = AT RISK
            RETURN st.name AS store, p.name AS product,
                   k.qty AS stock, k.reorderLevel AS reorder,
                   s.name AS supplier, round(onTime * 100) AS onTimePct,
                   CASE WHEN onTime < rule.threshold
                        THEN 'AT RISK'
                        ELSE 'ok - supplier reliable' END AS verdict,
                   collect(alt.name) AS substitutes
            ORDER BY verdict, stock
        """)],
        "takeaway": "Oat Milk (East) and Organic Spinach (Southport) are AT RISK because GreenFarm is "
                    "unreliable. Greek Yogurt is also low, but its supplier is reliable, so the rule "
                    "correctly does NOT flag it. Eggs/Orange Juice are out of stock in the South (Story 2) "
                    "but come from reliable suppliers, so a delivery will fix them.",
    },
    # ------------------------------------------------------------------
    {
        "title": "Q2. If GreenFarm Co fails, what is affected?",
        "hops": "Supplier <-SUPPLIED_BY- Product <-CONTAINS- Order <-PLACED- Customer -BELONGS_TO-> Segment",
        "queries": [
            ("Products and categories affected", """
            MATCH (s:Supplier {name: 'GreenFarm Co'})<-[:SUPPLIED_BY]-(p:Product)-[:IN_CATEGORY]->(c:Category)
            RETURN p.name AS product, c.name AS category, p.price AS price
            ORDER BY category
            """),
            ("Customer segments affected (who buys GreenFarm products?)", """
            // A 4-hop walk. In SQL this would be 5 tables joined together.
            MATCH (:Supplier {name: 'GreenFarm Co'})<-[:SUPPLIED_BY]-(p:Product)
                  <-[line:CONTAINS]-(o:Order)<-[:PLACED]-(c:Customer)-[:BELONGS_TO]->(seg:Segment)
            RETURN seg.name AS segment,
                   count(DISTINCT c) AS customers,
                   round(sum(line.qty * line.unitPrice), 2) AS revenueAtRisk
            ORDER BY revenueAtRisk DESC
            """),
            ("Stores affected", """
            MATCH (:Supplier {name: 'GreenFarm Co'})<-[:SUPPLIED_BY]-(p:Product)
                  <-[line:CONTAINS]-(o:Order)-[:FROM_STORE]->(st:Store)-[:IN_REGION]->(r:Region)
            RETURN st.name AS store, r.name AS region,
                   round(sum(line.qty * line.unitPrice), 2) AS revenueAtRisk
            ORDER BY revenueAtRisk DESC
            """),
        ],
        "takeaway": "One question, answered by walking from a supplier all the way to customer segments. "
                    "Health-Conscious customers are hit hardest: they buy most of GreenFarm's products.",
    },
    # ------------------------------------------------------------------
    {
        "title": "Q3. Which products have a price problem, and what can we offer instead?",
        "hops": "Review -ABOUT-> Product <-SUBSTITUTE_FOR- Product  + BusinessRule",
        "queries": [("Price complaints, judged by rule BR-PRICE-COMPLAINT", """
            MATCH (rule:BusinessRule {ruleId: 'BR-PRICE-COMPLAINT'})

            // Low-star reviews whose TEXT mentions price (unstructured -> structured).
            // =~ is a regular-expression match; (?i) makes it case-insensitive.
            MATCH (rv:Review)-[:ABOUT]->(p:Product)
            WHERE rv.rating <= 2
              AND rv.text =~ '(?i).*(price|expensive|pricey|overpriced).*'
            WITH rule, p, count(rv) AS complaints, collect(rv.text)[0..2] AS examples

            // Only suggest substitutes that are actually cheaper
            OPTIONAL MATCH (alt:Product)-[:SUBSTITUTE_FOR]->(p)
            WHERE alt.price < p.price
            RETURN p.name AS product, p.price AS price, complaints,
                   CASE WHEN complaints >= rule.threshold
                        THEN 'PRICE PROBLEM' ELSE 'below threshold' END AS verdict,
                   collect(alt.name + ' ($' + toString(alt.price) + ')') AS cheaperOption,
                   examples
            ORDER BY complaints DESC
        """)],
        "takeaway": "Premium Almond Butter crosses the threshold; Classic Peanut Butter is the cheaper "
                    "substitute. Cold Brew has complaints too, but too few to act on. 'Great value for the "
                    "price!' (5 stars) is ignored because it is not a low rating.",
    },
    # ------------------------------------------------------------------
    {
        "title": "Q4. Why did South region revenue drop in November?",
        "hops": "Order -FROM_STORE-> Store -IN_REGION-> Region <-RUNS_IN- Promotion -APPLIES_TO-> Product",
        "queries": [
            ("Step A - WHAT happened: revenue by region, Oct vs Nov (information)", """
            MATCH (o:Order)-[:FROM_STORE]->(:Store)-[:IN_REGION]->(r:Region)
            WITH r.name AS region,
                 sum(CASE WHEN o.date.month = 10 THEN o.total ELSE 0 END) AS oct,
                 sum(CASE WHEN o.date.month = 11 THEN o.total ELSE 0 END) AS nov
            RETURN region, round(oct, 2) AS octRevenue, round(nov, 2) AS novRevenue,
                   round(100 * (nov - oct) / oct) AS changePct
            ORDER BY changePct
            """),
            ("Step B - WHY (cause 1): promotions in the South that ended before November", """
            MATCH (pr:Promotion)-[:RUNS_IN]->(:Region {name: 'South'})
            WHERE pr.endDate < date('2026-11-01')
            // [pattern | expression] is a "pattern comprehension": a mini-query that returns a list
            RETURN pr.name AS promotion, pr.discountPct AS discountPct, pr.endDate AS ended,
                   [(pr)-[:APPLIES_TO]->(p) | p.name] AS products
            """),
            ("Step C - WHY (cause 2): South products now out of stock that sold well in October", """
            MATCH (st:Store)-[:IN_REGION]->(:Region {name: 'South'})
            MATCH (st)-[k:STOCKS]->(p:Product)
            WHERE k.qty = 0
            OPTIONAL MATCH (st)<-[:FROM_STORE]-(o:Order)-[line:CONTAINS]->(p)
            WHERE o.date.month = 10
            RETURN st.name AS store, p.name AS product,
                   round(sum(line.qty * line.unitPrice), 2) AS octRevenue,
                   EXISTS { (:Promotion)-[:APPLIES_TO]->(p) } AS wasPromoted
            ORDER BY store, product
            """),
        ],
        "takeaway": "Step A is information (WHAT). Steps B+C are knowledge (WHY): the Autumn Savings promo "
                    "ended Oct 31, and two of its products then ran out of stock in both South stores. "
                    "Only connected data can explain the drop.",
    },
]


# ----------------------------------------------------------------------
# Pretty-print results as a table
# ----------------------------------------------------------------------

def fmt(value):
    if isinstance(value, list):
        value = ", ".join(str(v) for v in value) if value else "-"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value)
    return text if len(text) <= 60 else text[:57] + "..."


def print_table(records, keys):
    rows = [[fmt(r[k]) for k in keys] for r in records]
    widths = [max(len(k), *(len(row[i]) for row in rows)) if rows else len(k) for i, k in enumerate(keys)]
    line = "  " + "-+-".join("-" * w for w in widths)
    print("  " + " | ".join(k.ljust(w) for k, w in zip(keys, widths)))
    print(line)
    for row in rows:
        print("  " + " | ".join(c.ljust(w) for c, w in zip(row, widths)))
    if not rows:
        print("  (no results)")


def main():
    picked = [int(a) for a in sys.argv[1:] if a.isdigit()]
    driver = get_neo4j_driver()
    for i, q in enumerate(QUESTIONS, start=1):
        if picked and i not in picked:
            continue
        print("\n" + "=" * 90)
        print(q["title"])
        print("Path walked:", q["hops"])
        print("=" * 90)
        for subtitle, cypher in q["queries"]:
            records, summary, keys = driver.execute_query(cypher)
            ms = summary.result_available_after
            print(f"\n> {subtitle}   [{ms} ms]")
            print_table(records, keys)
        print(f"\nKNOWLEDGE: {q['takeaway']}")
    driver.close()


if __name__ == "__main__":
    main()

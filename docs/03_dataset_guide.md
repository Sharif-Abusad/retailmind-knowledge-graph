# 03 - Dataset Guide: from 16 spreadsheets to a knowledge graph

> Goal of this document: be able to say *"this was my data, I examined it, and this is exactly
> how and why I turned it into nodes and relationships in Neo4j."*
> Every number below was checked against the CSV files and the live Neo4j database.

---

## 1. The big picture in one minute

| | Count |
|---|---|
| CSV files (think: Excel sheets) | **16** |
| Total CSV rows | **2,387** |
| Time period covered | **1 Sep 2026 – 30 Nov 2026** (3 months) |
| Total sales in the data | **$8,113.92** |
| Graph nodes created from the CSVs | **625** |
| Graph relationships created from the CSVs | **2,894** |
| + technical (AIDLC) layer from Step 5 | +31 nodes, +49 relationships |
| **Total in Neo4j** | **656 nodes, 2,943 relationships** |
| Node types (labels) | 17 (12 business + 5 technical) |
| Relationship types | 24 |
| Deepest chain between two business nodes | **7 hops** |

**The whole conversion in 3 sentences:**
1. A row that describes a **thing** (a store, a customer, an order) → becomes a **node**.
2. A column that **points to another sheet** (like `supplierId` in products) → becomes an **arrow (relationship)**.
3. A sheet whose only job is to **link two other sheets** (like `order_items`) → becomes **arrows with properties**, not nodes.

The data is **synthetic** (made by `src/generate_data.py` with a fixed random seed of 42, so it is identical every
time). It looks like a real retailer's data, and I planted a few business problems in it on purpose (section 8),
so the graph has real problems to find.

---

## 2. The 16 sheets, in 3 groups

Think of a retail company's data warehouse. Every sheet belongs to one of three kinds:

### Group A: Master data (the "nouns", which change rarely) → become **nodes**

| CSV | Rows | One row = | Key (unique ID) | Points to (foreign key) |
|---|---|---|---|---|
| `regions.csv` | 4 | a sales region | `name` | — |
| `stores.csv` | 5 | a shop | `storeId` (S01…S05) | `region` → regions |
| `segments.csv` | 4 | a customer type | `name` | — |
| `suppliers.csv` | 10 | a company that sells to us | `supplierId` (SUP01…SUP10) | — |
| `products.csv` | 50 | an item on the shelf | `sku` (P001…P050) | `supplierId` → suppliers, `category` (text) |
| `customers.csv` | 60 | a loyalty-card customer | `customerId` (C0001…C0060) | `segment` → segments |
| `promotions.csv` | 3 | a discount campaign | `promoId` (PR01…PR03) | `region` → regions |
| `business_rules.csv` | 3 | a business definition | `ruleId` | — |

### Group B: Transactions (the "events", one row each time something happens) → become **nodes**

| CSV | Rows | One row = | Key | Points to |
|---|---|---|---|---|
| `orders.csv` | 312 | one checkout / receipt | `orderId` | `customerId` → customers, `storeId` → stores |
| `shipments.csv` | 112 | one delivery truck from a supplier | `shipmentId` | `supplierId` → suppliers, `storeId` → stores |
| `reviews.csv` | 53 | one product review | `reviewId` | `customerId` → customers, `sku` → products |

### Group C: Link (bridge) tables (they only connect two sheets) → become **relationships**

| CSV | Rows | One row = | Connects | Extra columns (become relationship properties) |
|---|---|---|---|---|
| `order_items.csv` | 940 | one line on a receipt | order ↔ product | `qty`, `unitPrice` |
| `shipment_items.csv` | 558 | one line on a delivery note | shipment ↔ product | `qty` |
| `inventory.csv` | 250 | stock of one product in one store | store ↔ product | `qty`, `reorderLevel` |
| `promotion_products.csv` | 10 | a product included in a promotion | promotion ↔ product | — |
| `substitutes.csv` | 13 | "B can replace A" | product ↔ product | — |

Totals: master 139 rows + transactions 477 rows + links 1,771 rows = **2,387 rows**.

> `inventory.csv` has exactly 250 rows = 5 stores × 50 products. Every store has a row for every product.

---

## 3. How the sheets are connected (the "Excel view")

In Excel you would connect these sheets with **VLOOKUP** on the ID columns. Every arrow below is one such lookup:

```
                     regions.csv
                   ▲            ▲
          region   │            │  region
              stores.csv     promotions.csv ◄── promotion_products.csv ──► products.csv
               ▲      ▲
      storeId  │      │ storeId
         orders.csv   shipments.csv ──supplierId──► suppliers.csv ◄──supplierId── products.csv
          │    ▲           ▲                                                   │   ▲  ▲
customerId│    │orderId    │shipmentId                                category  │   │  │
          ▼    │           │                                    (text column)◄─┘   │  │
   customers.csv  order_items.csv ──sku──► products.csv                             │  │
       │    ▲                                                   shipment_items ─sku─┘  │
segment│    │customerId                                         inventory ──sku───────┘
       ▼    │                                                   (also storeId → stores)
 segments.csv   reviews.csv ──sku──► products.csv
                                                    substitutes.csv: sku ──► products, substituteForSku ──► products
```

The complete list of foreign keys (every one became a relationship):

| Sheet.column | → Sheet | Became relationship |
|---|---|---|
| stores.region | regions | `(Store)-[:IN_REGION]->(Region)` |
| products.supplierId | suppliers | `(Product)-[:SUPPLIED_BY]->(Supplier)` |
| products.category | *(no sheet, text only)* | `(Product)-[:IN_CATEGORY]->(Category)` |
| customers.segment | segments | `(Customer)-[:BELONGS_TO]->(Segment)` |
| orders.customerId | customers | `(Customer)-[:PLACED]->(Order)` |
| orders.storeId | stores | `(Order)-[:FROM_STORE]->(Store)` |
| order_items.orderId + sku | orders + products | `(Order)-[:CONTAINS {qty, unitPrice}]->(Product)` |
| shipments.supplierId | suppliers | `(Shipment)-[:FROM]->(Supplier)` |
| shipments.storeId | stores | `(Shipment)-[:TO]->(Store)` |
| shipment_items.shipmentId + sku | shipments + products | `(Shipment)-[:CARRIES {qty}]->(Product)` |
| inventory.storeId + sku | stores + products | `(Store)-[:STOCKS {qty, reorderLevel}]->(Product)` |
| reviews.customerId | customers | `(Customer)-[:WROTE]->(Review)` |
| reviews.sku | products | `(Review)-[:ABOUT]->(Product)` |
| promotions.region | regions | `(Promotion)-[:RUNS_IN]->(Region)` |
| promotion_products.promoId + sku | promotions + products | `(Promotion)-[:APPLIES_TO]->(Product)` |
| substitutes.sku + substituteForSku | products + products | `(Product)-[:SUBSTITUTE_FOR]->(Product)` |
| *(added by the loader)* | business_rules | `(BusinessRule)-[:DEPENDS_ON]->(BusinessRule)` |

**The problem with the Excel view:** to answer *"which customer segments are hurt by GreenFarm's late deliveries?"*
you need to VLOOKUP across **5 sheets** (suppliers → products → order_items → orders → customers → segments).
In the graph it is **one path** that you can see.

---

## 4. Conversion rules: what became what, and why

| Rule | Example | Why |
|---|---|---|
| **R1** Row in a master sheet → node | each row of `stores.csv` → a `:Store` node | it is a real thing with its own identity |
| **R2** Transaction row → node (not an arrow) | each order → an `:Order` node | an order has its own data (date, total) **and** connects 3+ things (customer, store, many products). An arrow can only connect two. Turning an event into a node like this is called **reification**. |
| **R3** Foreign-key column → arrow | `products.supplierId` → `SUPPLIED_BY` | this is the "link" that was hidden in an ID column |
| **R4** Bridge sheet → arrow **with properties** | `order_items` → `CONTAINS {qty, unitPrice}` | a line item has no meaning alone. It is "how much of product X was in order Y", which is a property of the link. |
| **R5** Repeated text value → its own node | `category` text "Dairy" → `:Category` node | 9 categories are shared by 50 products, and a node lets you start a question from "Dairy" |
| **R6** Fact that belongs to a pair → property on the arrow | stock `qty` is on `STOCKS`, not on Product | Oat Milk has **different** stock in each store, so the number belongs to the store-product pair |
| **R7** Everything else → property | `price`, `city`, `rating`, `date` | plain descriptive values |
| **R8** Every node gets a unique key + constraint | `Product.sku`, `Order.orderId` | prevents duplicates. Re-running the loader (with MERGE) changes nothing. |

### Why `Category` and `Region` have no ID column
They only exist as text in other sheets. The loader creates them with `MERGE (:Category {name: row.category})`,
so "Dairy" mentioned on 6 product rows becomes **one** node with 6 arrows.

---

## 5. The result in Neo4j: every node type

| Node label | Count | Comes from | Properties |
|---|---|---|---|
| Region | 4 | regions.csv | name |
| Store | 5 | stores.csv | storeId, name, city |
| Segment | 4 | segments.csv | name, description |
| Supplier | 10 | suppliers.csv | supplierId, name, country |
| Category | 9 | products.csv `category` column | name |
| Product | 50 | products.csv | sku, name, price, unit |
| Customer | 60 | customers.csv | customerId, name, city, joinedDate |
| Order | 312 | orders.csv | orderId, date, total |
| Shipment | 112 | shipments.csv | shipmentId, expectedDate, deliveredDate, delayDays |
| Review | 53 | reviews.csv | reviewId, date, rating, text |
| Promotion | 3 | promotions.csv | promoId, name, discountPct, startDate, endDate |
| BusinessRule | 3 | business_rules.csv | ruleId, name, description, threshold |
| **Business total** | **625** | 139 master + 477 events + 9 categories | |
| BusinessConcept, Table, Service, API, Team | 7 + 8 + 5 + 7 + 4 = 31 | `src/aidlc_layer.py` (Step 5) | technical layer |

## 6. Every relationship type

| Relationship | Count | From CSV | Properties |
|---|---|---|---|
| `(Order)-[:CONTAINS]->(Product)` | 940 | order_items | qty, unitPrice |
| `(Shipment)-[:CARRIES]->(Product)` | 558 | shipment_items | qty |
| `(Customer)-[:PLACED]->(Order)` | 312 | orders.customerId | |
| `(Order)-[:FROM_STORE]->(Store)` | 312 | orders.storeId | |
| `(Store)-[:STOCKS]->(Product)` | 250 | inventory | qty, reorderLevel |
| `(Shipment)-[:FROM]->(Supplier)` | 112 | shipments.supplierId | |
| `(Shipment)-[:TO]->(Store)` | 112 | shipments.storeId | |
| `(Customer)-[:BELONGS_TO]->(Segment)` | 60 | customers.segment | |
| `(Customer)-[:WROTE]->(Review)` | 53 | reviews.customerId | |
| `(Review)-[:ABOUT]->(Product)` | 53 | reviews.sku | |
| `(Product)-[:IN_CATEGORY]->(Category)` | 50 | products.category | |
| `(Product)-[:SUPPLIED_BY]->(Supplier)` | 50 | products.supplierId | |
| `(Product)-[:SUBSTITUTE_FOR]->(Product)` | 13 | substitutes | |
| `(Promotion)-[:APPLIES_TO]->(Product)` | 10 | promotion_products | |
| `(Store)-[:IN_REGION]->(Region)` | 5 | stores.region | |
| `(Promotion)-[:RUNS_IN]->(Region)` | 3 | promotions.region | |
| `(BusinessRule)-[:DEPENDS_ON]->(BusinessRule)` | 1 | loader | |
| **Business total** | **2,894** | 1,771 from link sheets + 1,123 from FK columns | |
| Technical layer (READS 12, OWNS 8, STORES 8, PART_OF 7, CONCERNS 6, MAINTAINED_BY 5, IMPLEMENTED_IN 3) | 49 | aidlc_layer.py | |

### Proof that nothing was lost
Every row of every CSV became exactly one node or one relationship. The counts match one to one:
`order_items` 940 rows = 940 `CONTAINS` · `inventory` 250 = 250 `STOCKS` · `shipment_items` 558 = 558 `CARRIES` ·
`orders` 312 = 312 `PLACED` = 312 `FROM_STORE` · `reviews` 53 = 53 `WROTE` = 53 `ABOUT` · `customers` 60 = 60 `BELONGS_TO`.
So every foreign key found its target. There are **no broken links and no orphan rows**.

---

## 7. Levels and depth: "how deep does the graph go?"

### 7a. It is not a tree, it is a graph
In a **tree**, every item has exactly **one** parent (like folders on a PC).
Our data has a few small trees inside it, but most nodes have **many** parents and neighbours.
For example, a Product is connected to its Category, its Supplier, the Stores that stock it, the Orders that contain it,
the Shipments that carry it, its Reviews, Promotions, and Substitutes: **8 different relationship types**.
That's why it is a graph.

### 7b. The 4 levels (from general to detailed)

```
LEVEL 1  Groupings      Region (4)   Segment (4)   Category (9)   Supplier (10)
                           │             │              │              │
LEVEL 2  Main entities   Store (5)   Customer (60)   Product (50) ─────┘
                           │             │              ▲
LEVEL 3  Events          Order (312) ◄───┘   Shipment (112)   Review (53)   Promotion (3)
                           │                     │
LEVEL 4  Line details    CONTAINS (940)       CARRIES (558)       STOCKS (250)
         (on arrows)     qty, unitPrice       qty                 qty, reorderLevel
```

The trees hidden inside:
| Tree | Levels | Path |
|---|---|---|
| Location | 2 | Region → Store |
| Product | 2 | Category → Product (and Supplier → Product) |
| Customer purchase | 4 | Segment → Customer → Order → Product (via a line item) |
| Supply | 3 | Supplier → Shipment → Store (Shipment carries Products) |

### 7c. Maximum depth = 7 hops (and how to prove it)
"Depth" here means: take the two nodes that are **farthest apart**, and count the arrows on the **shortest**
route between them. In graph theory this is called the graph's **diameter**.
(I use the *shortest* route because a wandering route can be made as long as you like by going back and forth.)

**Proof query** (run it in Neo4j Browser; it checks all 193,131 pairs of business nodes in about 3 seconds):
```cypher
MATCH (a), (b)
WHERE elementId(a) < elementId(b)        // each pair once
  AND NONE(l IN labels(a) + labels(b)
           WHERE l IN ['BusinessRule','API','Service','Table','Team','BusinessConcept'])
MATCH p = shortestPath((a)-[*..15]-(b))  // shortest route, any direction
RETURN length(p) AS hops, count(*) AS pairs
ORDER BY hops
```
Result:

| hops | pairs |
|---|---|
| 1 | 2,888 |
| 2 | 61,860 |
| 3 | 112,779 |
| 4 | 14,808 |
| 5 | 739 |
| 6 | 54 |
| **7** | **3** ← maximum |

- 622 business nodes → 622 × 621 / 2 = **193,131 pairs**, and the counts above add up to exactly that.
  So **every node can reach every other node** (one connected graph), and no pair is more than 7 apart.
- Most pairs are only **3 hops** apart. The graph is well connected, which is typical for retail data.
- The 3 farthest pairs all end at **Eric Carney**, a customer with **no orders**. He is only reachable through
  his Segment:
  ```
  Segment:Premium → Joe Martinez → Order O00006 → Orange Juice → Order O00136
       → Daniel Bright → Segment:Family → Eric Carney          (7 hops)
  ```
- The technical layer (API, Service, Table, Team, BusinessConcept) and BusinessRule are left out because they form a
  **separate island**. They describe the software, so they are not linked to individual orders or customers.

**Two different "depths". Don't mix them up:**
1. **Graph diameter = 7**: the farthest two nodes (proved above).
2. **Query depth**: how many arrows a *question* follows. My longest useful business chain is also 7 hops:
   `Segment ← Customer → Order → Product → Supplier ← Shipment → Store → Region`.
   My demo questions use 2–4 hops (table below).

### 7d. How deep each demo question goes

| Question | Hops | Path |
|---|---|---|
| Q1 Stock risk | 3 | Store → (STOCKS) Product → Supplier ← Shipment |
| Q2 Supplier impact | 4 | Supplier ← Product ← Order ← Customer → Segment |
| Q3 Price complaints | 2–3 | Customer → Review → Product → (SUBSTITUTE_FOR) cheaper Product |
| Q4 South sales drop | 3 | Region ← Store ← Order, plus Promotion → Product ← Store (STOCKS) |
| AIDLC context | 3 | BusinessConcept ← Table ← Service → Team, + API, BusinessRule |

**This is the point of a graph:** in SQL, each hop is one more JOIN. 7 hops = 7 JOINs across 8 tables.
In a graph, it is just following arrows.

### 7e. How the technical layer connects
```
(Team) ◄─MAINTAINED_BY─ (Service) ─OWNS─► (Table) ─STORES─► (BusinessConcept)
(API) ─PART_OF─► (Service)        (API) ─READS─► (Table)
(BusinessRule) ─IMPLEMENTED_IN─► (API)      (BusinessRule) ─CONCERNS─► (BusinessConcept)
```
`BusinessRule` is the **bridge** between the two layers. It belongs to the business data (from business_rules.csv) and
also points to the code (the API that implements it).

---

## 8. What I examined in the data (profiling)

| Check | Result |
|---|---|
| Date range | 2026-09-01 → 2026-11-30 |
| Products per order | min 1, avg 3.0, max 5 |
| Orders per customer | min 0, avg 5.2, max 13 |
| Products per shipment | min 3, avg 5.0, max 7 |
| Customers per segment | Premium 16, Family 15, Health-Conscious 15, Budget Shopper 14 |
| Products per category | Pantry 9 · Beverages 6 · Dairy 6 · Snacks 6 · Bakery 5 · Household 5 · Produce 5 · Dairy Alternatives 4 · Frozen 4 |
| Products per supplier | 3 to 7 (GreenFarm Co supplies 4) |
| Review ratings | 5★ 20 · 4★ 14 · 3★ 7 · 2★ 6 · 1★ 6 |

### The planted stories (what the data is hiding)

| Story | Where it is in the CSVs | What the graph finds |
|---|---|---|
| **Unreliable supplier** | `shipments.csv`: GreenFarm (SUP03) has delayDays > 0 on 8 of 12 shipments | on-time rate 33% (others ≥ 80%) |
| **Stock-out risk** | `inventory.csv`: S04 + P017 Oat Milk qty 4 / reorder 25; S02 + P016 Spinach 6 / 20 | both are low **and** come from GreenFarm → at risk |
| Decoy (not a risk) | `inventory.csv`: S01 Greek Yogurt 8 / 20 | low, but the supplier is reliable → not flagged |
| **South sales drop** | `orders.csv`: South Sep $1,151 → Oct $1,467 → Nov $681 | the promo ended 31 Oct, and Eggs and Orange Juice are at 0 stock in S02/S03 |
| **Price complaints** | `reviews.csv`: 6 low ratings mention price on P027 Premium Almond Butter | over the threshold of 3 → suggest the cheaper substitute P028 ($4.49) |
| Decoy (below threshold) | `reviews.csv`: 2 complaints on Cold Brew | not flagged |

Each story **needs several sheets at once**. No single CSV shows the problem. That's why it is a good test for a graph.

---

## 9. Walk-through: one order, in Excel vs in the graph

**Excel view.** To understand receipt `O00002` you need 7 sheets:
1. `orders.csv`: `O00002, C0054, S01, 2026-09-29, 51.98`
2. `customers.csv` → C0054 = Sean Rasmussen, segment **Premium**
3. `stores.csv` → S01 = RetailMind Northgate, region **North**
4. `order_items.csv` → 5 lines: P041×1, P042×3, P012×3, P021×2, P024×3
5. `products.csv` → names, categories, supplier IDs
6. `suppliers.csv` → supplier names
7. (category is text inside products)

**Graph view.** One query, one picture:
```cypher
MATCH (seg)<-[:BELONGS_TO]-(c)-[:PLACED]->(o:Order {orderId:'O00002'})-[:FROM_STORE]->(s)-[:IN_REGION]->(r)
MATCH (o)-[x:CONTAINS]->(p)-[:SUPPLIED_BY]->(sup)
MATCH (p)-[:IN_CATEGORY]->(cat)
RETURN seg, c, o, s, r, p, sup, cat
```
| Product | Qty × price | Category | Supplier |
|---|---|---|---|
| Apple Juice | 1 × 3.49 | Beverages | PureSpring Beverages |
| Frozen Peas | 3 × 1.99 | Frozen | FrostBite Foods |
| Bananas | 3 × 1.19 | Produce | HarvestBox Produce |
| Basmati Rice | 2 × 5.99 | Pantry | PantryPlus Wholesale |
| Olive Oil | 3 × 8.99 | Pantry | PantryPlus Wholesale |
| **Total** | **$51.98** (matches `orders.total`) | | |

Run the query in Neo4j Browser. You'll see Sean in the middle, connected to Premium, his order, Northgate → North,
and 5 products with their categories and suppliers. That's the whole receipt with its context, in one view.

---

## 10. Likely questions from Sir, with short answers

**Q: Why is Order a node and not just a relationship between Customer and Product?**
An order has its own facts (date, total) and connects a customer, a store **and** many products. A relationship
connects only two nodes, so the order must be a node (reification).

**Q: Why are order_items a relationship and not a node?**
A line item has no identity of its own. It is just "qty of product X in order Y", so it fits as properties on the arrow
(`CONTAINS {qty, unitPrice}`). Fewer nodes, same information.

**Q: Why is stock on the STOCKS relationship and not on Product?**
Stock depends on **both** the store and the product. Oat Milk has 4 in Eastwood but more elsewhere.

**Q: Why is Category a node when it was only a text column?**
So you can start a question from it ("all Dairy sales") and so 50 products share 9 nodes instead of repeating text.

**Q: How many levels deep is your graph?**
4 conceptual levels (groupings → entities → events → line details). The two farthest business nodes are
7 hops apart (the graph's diameter). I proved it with a shortestPath query over all 193,131 node pairs (section 7c).
My demo questions use 2–4 hops.

**Q: How did you make sure no data was lost?**
The row counts match the relationship counts exactly (940 = 940, 250 = 250, …). Every ID has a uniqueness
constraint, and the loader uses MERGE, so loading twice creates no duplicates.

**Q: Is this real data?**
No, it is synthetic, generated with a fixed seed so it is reproducible. The **structure** (orders, inventory, shipments,
reviews) is what real retail systems (POS, ERP, WMS) have. With real data, only the loader's input would change.
The ontology and the questions would stay the same.

**Q: What is the difference between the CSVs and the graph?**
The CSVs are **data** (separate facts). The graph connects them into **information** (who is linked to what). The business
rules plus the questions turn that into **knowledge** (GreenFarm is unreliable, and that puts Oat Milk at risk in Eastwood).
That's the DIKW pyramid from doc 01.

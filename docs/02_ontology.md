# 02 — The RetailMind Ontology (the rulebook of our graph)

> An **ontology** defines *what kinds of things* exist in our world, *what we
> know about each*, and *how they are allowed to connect*. We design it
> **before** writing code, the same way an architect draws plans before building.

---

## 1. Naming conventions (so everyone, and the AI, reads it the same way)

| Element          | Convention                  | Example                     |
|------------------|-----------------------------|-----------------------------|
| Node label       | PascalCase, **singular** noun | `Customer`, `BusinessRule`  |
| Relationship     | UPPER_SNAKE_CASE **verb**   | `PLACED`, `SUPPLIED_BY`     |
| Property         | camelCase                   | `reorderLevel`, `unitPrice` |
| Unique ID        | `<thing>Id` or `sku`        | `customerId`, `sku`         |

Read any relationship as a sentence: `(Customer)-[:PLACED]->(Order)` = "a customer placed an order".

---

## 2. The picture

```mermaid
graph LR
    Customer -- BELONGS_TO --> Segment
    Customer -- PLACED --> Order
    Customer -- WROTE --> Review
    Review -- ABOUT --> Product
    Order -- "CONTAINS {qty, unitPrice}" --> Product
    Order -- FROM_STORE --> Store
    Store -- IN_REGION --> Region
    Store -- "STOCKS {qty, reorderLevel}" --> Product
    Product -- IN_CATEGORY --> Category
    Product -- SUPPLIED_BY --> Supplier
    Product -- SUBSTITUTE_FOR --> Product
    Shipment -- FROM --> Supplier
    Shipment -- TO --> Store
    Shipment -- "CARRIES {qty}" --> Product
    Promotion -- APPLIES_TO --> Product
    Promotion -- RUNS_IN --> Region
```

(VS Code with a Mermaid extension, or GitHub, draws this as a diagram.)

---

## 3. Node types (the "things")

| Label          | Unique key    | Other properties                                     | Comes from (source system) |
|----------------|---------------|------------------------------------------------------|----------------------------|
| `Customer`     | `customerId`  | `name`, `city`, `joinedDate`                         | CRM                        |
| `Segment`      | `name`        | `description`                                        | Marketing                  |
| `Order`        | `orderId`     | `date`, `total`                                      | Point-of-sale              |
| `Product`      | `sku`         | `name`, `price`, `unit`                              | Product catalogue          |
| `Category`     | `name`        |                                                      | Product catalogue          |
| `Supplier`     | `supplierId`  | `name`, `country`                                    | Procurement                |
| `Store`        | `storeId`     | `name`, `city`                                       | Operations                 |
| `Region`       | `name`        |                                                      | Operations                 |
| `Shipment`     | `shipmentId`  | `expectedDate`, `deliveredDate`, `delayDays`         | Logistics                  |
| `Review`       | `reviewId`    | `rating` (1–5), `text`, `date`                       | Reviews app                |
| `Promotion`    | `promoId`     | `name`, `discountPct`, `startDate`, `endDate`        | Marketing                  |
| `BusinessRule` | `ruleId`      | `name`, `description`, `threshold`                   | Business policy docs       |

---

## 4. Relationship types (the "connections")

| Relationship                                  | Meaning                                  | Properties           |
|-----------------------------------------------|------------------------------------------|----------------------|
| `(Customer)-[:BELONGS_TO]->(Segment)`         | customer's marketing segment             |                      |
| `(Customer)-[:PLACED]->(Order)`               | who placed the order                     |                      |
| `(Order)-[:CONTAINS]->(Product)`              | an order line                            | `qty`, `unitPrice`   |
| `(Order)-[:FROM_STORE]->(Store)`              | where it was bought                      |                      |
| `(Store)-[:IN_REGION]->(Region)`              | store location                           |                      |
| `(Store)-[:STOCKS]->(Product)`                | current inventory                        | `qty`, `reorderLevel`|
| `(Product)-[:IN_CATEGORY]->(Category)`        | catalogue classification                 |                      |
| `(Product)-[:SUPPLIED_BY]->(Supplier)`        | who supplies it                          |                      |
| `(Product)-[:SUBSTITUTE_FOR]->(Product)`      | a cheaper or alternative product         |                      |
| `(Shipment)-[:FROM]->(Supplier)`              | sender                                   |                      |
| `(Shipment)-[:TO]->(Store)`                   | receiver                                 |                      |
| `(Shipment)-[:CARRIES]->(Product)`            | what was shipped                         | `qty`                |
| `(Customer)-[:WROTE]->(Review)`               | review author                            |                      |
| `(Review)-[:ABOUT]->(Product)`                | reviewed product                         |                      |
| `(Promotion)-[:APPLIES_TO]->(Product)`        | discounted product                       |                      |
| `(Promotion)-[:RUNS_IN]->(Region)`            | where the promo runs                     |                      |
| `(BusinessRule)-[:DEPENDS_ON]->(BusinessRule)`| one rule uses another rule               |                      |

---

## 5. Design decisions (the *why*). This is the important part.

Ontology design is about **choices**. Here are ours and the reasons behind them.

### Decision 1 — `Category` is a **node**, not a property on Product
- **Option A:** `Product {category: "Dairy"}`. Simple, but "Dairy" is just text.
- **Option B (chosen):** `(Product)-[:IN_CATEGORY]->(Category {name:"Dairy"})`
- **Why:** now Category is a *thing* we can connect to. We can ask "all
  products in Dairy" by starting at one node, attach promotions to a whole
  category, or later add `(Category)-[:SUBCATEGORY_OF]->(Category)` for a hierarchy.
- **Rule of thumb:** if you will ever want to **connect to it, group by it, or
  describe it further**, make it a node. If it's just a value (price, date), keep
  it a property.

### Decision 2 — `Order` sits **between** Customer and Product
- We could draw `(Customer)-[:BOUGHT]->(Product)` directly. It's shorter.
- **Why not:** we'd lose *when*, *where* (which store) and *what else was in the
  same basket*. The Order node keeps that context.
- **Trade-off:** queries are one hop longer. That's worth it.

### Decision 3 — `Shipment` is a **node**, not a relationship
- A shipment links **three** things (Supplier, Store, Product) and has its own
  facts (dates, delay). A relationship can only connect **two** nodes.
- Turning an event into a node like this is called **reification**. It's a very
  common EKG pattern for events: orders, shipments, payments, incidents.

### Decision 4 — Some facts live **on relationships**
- `qty` in stock is not a fact about the Store alone, nor the Product alone.
  It's a fact about **this store + this product**. So it goes on `STOCKS`.
- The same goes for `qty` and `unitPrice` on `CONTAINS` (the price paid *in that order*).

### Decision 5 — Supplier reliability is **calculated, not stored**
- We could store `Supplier {onTimeRate: 0.4}`, but that number goes stale the
  moment a new shipment arrives.
- Instead we **derive** it from the Shipment nodes at query time. The graph
  keeps the *facts* (each shipment's delay), and knowledge is **computed**
  from them, so it's always up to date.

### Decision 6 — Business rules are **nodes in the graph**
- `BusinessRule {ruleId: "BR-STOCK-RISK", threshold: ...}`
- **Why:** rules usually hide in code or spreadsheets. In the graph, both
  queries and AI agents can **read the rule and its threshold**, and in Step 5
  we connect each rule to the **software service that implements it**.
- Our three rules:

| ruleId             | Rule                                                                 | threshold |
|--------------------|----------------------------------------------------------------------|-----------|
| `BR-SUPPLIER-RELIABILITY` | A supplier is *unreliable* if its on-time delivery rate is below the threshold | `0.8` |
| `BR-STOCK-RISK`    | A product is at *stock-out risk* in a store if stock < reorder level **and** its supplier is unreliable | — |
| `BR-PRICE-COMPLAINT` | A product has a *price problem* if at least this many reviews of ≤2 stars mention price | `3` |

### Decision 7 — Every node type has a **unique key**
- `sku` for Product, `customerId` for Customer, and so on. Without unique keys,
  loading the same data twice creates **duplicates**: two "Oat Milk" nodes,
  and the graph silently gives wrong answers.
- In Step 3 we enforce this with **uniqueness constraints** in Neo4j.

---

## 6. What we deliberately left out (to keep it to 2 days)

Category hierarchy, product variants (sizes and colours), employees, payments,
returns, time-versioning (what the stock level was *last week*). A real EKG
would add these over time. The ontology is designed to **grow** without breaking
what already exists.

---

## 7. The second layer (Step 5): the technical / AIDLC ontology

| Node              | Example                                  | Key        |
|-------------------|------------------------------------------|------------|
| `BusinessConcept` | "Inventory" (with `inGraphAs` pattern)   | `name`     |
| `Table`           | `stock_levels`                           | `name`     |
| `Service`         | `inventory-service`                      | `name`     |
| `API`             | `GET /inventory/at-risk` (real, in `src/api.py`) | `endpoint` |
| `Team`            | "Supply Chain Tech"                      | `name`     |

```
(Team) <-MAINTAINED_BY- (Service) -OWNS-> (Table) -STORES-> (BusinessConcept)
(API) -PART_OF-> (Service)        (API) -READS-> (Table)
(BusinessRule) -IMPLEMENTED_IN-> (API)
(BusinessRule) -CONCERNS-> (BusinessConcept)
```

`BusinessConcept` is the **bridge**: it links business meaning to where it
lives in the software. The `BusinessRule` nodes from the business layer are
reused, so a rule now knows both *what it means* and *which code implements it*.

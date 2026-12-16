# 01 — Data, Information and Knowledge

> The question behind this project: how does an enterprise turn **raw data**
> into **knowledge** that people *and AI agents* can use? This note explains the
> three layers using our retail company, **RetailMind**.

---

## 1. The three layers in one picture

```
                    ▲  more meaning, more useful for decisions
                    │
   ┌────────────────┴────────────────┐
   │           KNOWLEDGE             │  "Oat Milk will stock out at the East store
   │  information + relationships    │   because its supplier is unreliable, and
   │  + context + rules              │   health-conscious customers will be hit."
   ├─────────────────────────────────┤
   │          INFORMATION            │  "East store sold 340 Oat Milk in Nov,
   │  data + context + organisation  │   down 22% from October."
   ├─────────────────────────────────┤
   │             DATA                │  order_id=8812, sku=P017, qty=2,
   │  raw facts, no context          │  store=S04, date=2026-11-02
   └─────────────────────────────────┘
```

(Some textbooks add a fourth layer on top, **wisdom**: knowing *what to do*
about it. In our project, the AI agent's recommendation plays that role.)

---

## 2. Each layer explained with RetailMind

### Layer 1 — Data: raw facts
Data is what systems record automatically. It answers nothing by itself.

| Source system         | Example data row                                   |
|-----------------------|----------------------------------------------------|
| Point-of-sale (POS)   | `O1043, C0087, S04, 2026-11-02`                    |
| Order lines           | `O1043, P017, qty=2, price=3.49`                   |
| Warehouse / inventory | `S04, P017, qty=4, reorder_level=25`               |
| Logistics             | `SH210, SUP03 → S04, expected 11-01, delivered 11-06` |
| Reviews app           | `R551, C0087, P022, 2 stars, "way too expensive"`  |

Looking at any one row, you **can't answer anything useful**. What is P017?
Is 4 units a lot or a little? Is a 5-day delay normal?

### Layer 2 — Information: data with context
When we **join, label and summarise** data, it becomes information. It
answers *what happened?*

- "P017 is **Oat Milk**, in the **Dairy Alternatives** category."
- "Store S04 (**East**) has **4 units** left, and its reorder level is **25**."
- "Supplier SUP03 (**GreenFarm Co**) delivered **6 of its last 10** shipments late."

This is what a typical **BI dashboard** gives you. It's useful, but every chart
answers its own question in isolation.

### Layer 3 — Knowledge: information connected by relationships and rules
Knowledge appears when we **connect** pieces of information and apply
**business rules**. It answers *why?*, *so what?* and *what if?*

> Oat Milk **is supplied by** GreenFarm Co → GreenFarm **is unreliable**
> (on-time rate 33%, and our rule says below 80% is unreliable) → the East
> store's stock **is below** its reorder level → **so** Oat Milk is at
> **stock-out risk** in the East → **and** the customers who buy it are mostly
> **Health-Conscious** → **a substitute** exists: Almond Milk, from a reliable
> supplier.

No single table holds that sentence. It comes from **following connections**
across five different source systems. **That chain of connections is what a
knowledge graph stores.**

---

## 3. Why a *graph* is the natural home for knowledge

Knowledge is mostly **relationships**: "is supplied by", "belongs to",
"is a substitute for", "is located in". A graph stores relationships as
first-class things, not as foreign keys you have to join at query time.

| Question                                         | Relational DB (tables)            | Knowledge Graph                   |
|--------------------------------------------------|-----------------------------------|-----------------------------------|
| "What did customer C0087 buy?"                   | Easy (1–2 joins)                  | Easy                              |
| "If GreenFarm fails, which customer segments are hit?" | 5 joins, hard to read         | Follow 4 arrows                   |
| "Why did South revenue drop?"                    | Many queries, done by hand        | Walk the connected causes         |
| Adding a new kind of relationship                | Schema migration, new join table  | Just add new relationship type    |

---

## 4. What makes it an *Enterprise* Knowledge Graph (EKG)

A knowledge graph becomes an **enterprise** KG when it:

1. **Joins data across silos.** Sales, inventory, logistics and reviews
   normally live in separate systems owned by separate teams. The EKG is the
   one place where they connect.
2. **Uses a shared vocabulary (the ontology).** Everyone, human or AI, agrees
   what "Customer", "Order" and "Supplier" mean. See `02_ontology.md`.
3. **Stores business rules as knowledge.** For example, "a supplier is
   unreliable if on-time rate < 80%" lives *in the graph*, not hidden in
   someone's spreadsheet.
4. **Describes the enterprise itself, not just its business data.** Which
   **systems, tables, APIs and teams** own which data. (That's our AIDLC layer
   in Step 5.)

---

## 5. Why this matters for AIDLC agents

An LLM is a brilliant reasoner with **zero knowledge of our company**. Ask it
"Why did South revenue drop?" and it will **guess** (hallucinate).

The EKG fixes that by giving the agent **context**:

```
 Question ──► Agent ──► asks the EKG (Cypher) ──► gets real, connected facts
                                                        │
 Answer  ◄── Agent reasons over those facts  ◄──────────┘
             (and can show the path it followed)
```

For a **software-building** (AIDLC) agent, the same idea applies. Before
writing a "low-stock alert" feature, the agent asks the EKG:
*which service owns inventory? which table? which business rule? which team?*
Then it writes code that fits the real enterprise, instead of inventing names.

**In one line:** data is what we record, information is what happened,
knowledge is why it happened and what is connected to it. The EKG is how we
give that knowledge to AI agents.

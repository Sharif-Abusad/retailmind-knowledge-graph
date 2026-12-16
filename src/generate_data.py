"""
generate_data.py - STEP 2: create a fake (but realistic) retail company.

Run:   .venv/Scripts/python.exe src/generate_data.py
Output: CSV files in the /data folder.

WHAT THIS SIMULATES
    A real enterprise doesn't have one big database. It has many SOURCE
    SYSTEMS owned by different teams: a CRM (customers), a point-of-sale
    system (orders), a warehouse system (inventory), a logistics system
    (shipments), a reviews app, and so on.

    Each CSV file we write is like an export from one of those systems.
    Notice that the CSVs link to each other only through ID columns
    (e.g. orders.csv has a "customerId" column). Those ID columns are
    "foreign keys". In Step 3 the loader will turn every foreign key into a
    real RELATIONSHIP in the graph. That is the heart of building an EKG.

THE 3 HIDDEN STORIES (planted on purpose)
    Raw rows never say "there is a problem". The problems only become
    visible when the data is CONNECTED. We plant three, so that our graph
    queries (Step 4) and the AI agent (Step 6) can discover them:

    Story 1 - Supply risk:
        Supplier "GreenFarm Co" delivers 60% of its shipments late.
        It supplies Oat Milk, and the East store (S04) has only 4 Oat Milk
        left (reorder level 25). -> Oat Milk is at stock-out risk.

    Story 2 - Revenue drop:
        The South region ran an "Autumn Savings" promotion (Sep-Oct). It
        ended on Oct 31, and in November two promoted products (Eggs and
        Orange Juice) ran out of stock in both South stores.
        -> South revenue falls in November.

    Story 3 - Price complaints:
        "Premium Almond Butter" gets several 1-2 star reviews that complain
        about the PRICE. A cheaper substitute exists: "Classic Peanut Butter".
"""

import csv
import random
from datetime import date, timedelta

from faker import Faker

from config import DATA_DIR

# A fixed "seed" makes the random numbers the SAME every run. So you (and
# your manager) always get identical data and identical query results.
random.seed(42)
fake = Faker("en_US")
Faker.seed(42)

START = date(2026, 9, 1)      # data covers Sep 1 - Nov 30, 2026
END = date(2026, 11, 30)

# ======================================================================
# 1. MASTER DATA - the slowly-changing "things" of the business
# ======================================================================

REGIONS = ["North", "South", "East", "West"]

STORES = [  # storeId, name, city, region
    ("S01", "RetailMind Northgate", "Northgate", "North"),
    ("S02", "RetailMind Southport", "Southport", "South"),
    ("S03", "RetailMind Riverside", "Riverside", "South"),
    ("S04", "RetailMind Eastwood", "Eastwood", "East"),
    ("S05", "RetailMind Westfield", "Westfield", "West"),
]

SEGMENTS = [  # name, description
    ("Health-Conscious", "Buys organic, plant-based and fresh produce"),
    ("Budget Shopper", "Price-sensitive; buys staples and household basics"),
    ("Family", "Large baskets of dairy, bakery and snacks"),
    ("Premium", "Buys premium beverages, frozen treats and specialty items"),
]

SUPPLIERS = [  # supplierId, name, country
    ("SUP01", "Sunrise Dairy", "USA"),
    ("SUP02", "Golden Crust Bakery", "USA"),
    ("SUP03", "GreenFarm Co", "USA"),          # <- Story 1: unreliable
    ("SUP04", "NutriPlant Foods", "Canada"),
    ("SUP05", "CrunchTime Snacks", "USA"),
    ("SUP06", "PureSpring Beverages", "USA"),
    ("SUP07", "HarvestBox Produce", "Mexico"),  # borderline reliable (~86%)
    ("SUP08", "PantryPlus Wholesale", "USA"),
    ("SUP09", "CleanHome Supplies", "USA"),
    ("SUP10", "FrostBite Foods", "Canada"),
]

# name, category, supplierId, price, unit   (SKU = P001, P002, ... in order)
PRODUCTS_RAW = [
    ("Whole Milk", "Dairy", "SUP01", 1.29, "1L"),
    ("Greek Yogurt", "Dairy", "SUP01", 2.49, "500g"),
    ("Cheddar Cheese", "Dairy", "SUP01", 4.99, "400g"),
    ("Salted Butter", "Dairy", "SUP01", 3.49, "250g"),
    ("Free-Range Eggs", "Dairy", "SUP01", 3.99, "12pk"),        # Story 2
    ("Cream Cheese", "Dairy", "SUP01", 2.29, "200g"),
    ("Sourdough Loaf", "Bakery", "SUP02", 3.99, "800g"),
    ("Whole Wheat Bread", "Bakery", "SUP02", 2.49, "700g"),
    ("Butter Croissants", "Bakery", "SUP02", 4.29, "4pk"),
    ("Bagels", "Bakery", "SUP02", 3.29, "6pk"),
    ("Blueberry Muffins", "Bakery", "SUP02", 4.49, "4pk"),
    ("Bananas", "Produce", "SUP07", 1.19, "1kg"),
    ("Gala Apples", "Produce", "SUP07", 2.99, "1kg"),
    ("Tomatoes", "Produce", "SUP07", 2.49, "1kg"),
    ("Avocados", "Produce", "SUP07", 3.99, "4pk"),
    ("Organic Spinach", "Produce", "SUP03", 2.99, "200g"),      # GreenFarm
    ("Oat Milk", "Dairy Alternatives", "SUP03", 3.49, "1L"),    # Story 1
    ("Almond Milk", "Dairy Alternatives", "SUP04", 3.29, "1L"),
    ("Soy Yogurt", "Dairy Alternatives", "SUP03", 2.79, "500g"),  # GreenFarm
    ("Coconut Milk", "Dairy Alternatives", "SUP04", 2.49, "400ml"),
    ("Basmati Rice", "Pantry", "SUP08", 5.99, "2kg"),
    ("Penne Pasta", "Pantry", "SUP08", 1.79, "500g"),
    ("Tomato Sauce", "Pantry", "SUP08", 2.29, "680g"),
    ("Olive Oil", "Pantry", "SUP08", 8.99, "1L"),
    ("Rolled Oats", "Pantry", "SUP08", 2.99, "1kg"),
    ("Honey", "Pantry", "SUP08", 6.49, "500g"),
    ("Premium Almond Butter", "Pantry", "SUP04", 12.99, "350g"),  # Story 3
    ("Classic Peanut Butter", "Pantry", "SUP08", 4.49, "500g"),  # cheap substitute
    ("Organic Granola", "Pantry", "SUP03", 5.49, "500g"),        # GreenFarm
    ("Sea Salt Chips", "Snacks", "SUP05", 2.99, "200g"),
    ("Tortilla Chips", "Snacks", "SUP05", 2.79, "300g"),
    ("Dark Chocolate Bar", "Snacks", "SUP05", 2.49, "100g"),
    ("Mixed Nuts", "Snacks", "SUP05", 6.99, "400g"),
    ("Granola Bars", "Snacks", "SUP05", 3.99, "6pk"),
    ("Popcorn", "Snacks", "SUP05", 2.29, "3pk"),
    ("Orange Juice", "Beverages", "SUP06", 3.99, "1L"),         # Story 2
    ("Sparkling Water", "Beverages", "SUP06", 4.99, "6pk"),
    ("Cold Brew Coffee", "Beverages", "SUP06", 4.49, "1L"),
    ("Green Tea", "Beverages", "SUP06", 3.49, "20 bags"),
    ("Cola", "Beverages", "SUP06", 5.49, "6pk"),
    ("Apple Juice", "Beverages", "SUP06", 3.49, "1L"),
    ("Frozen Peas", "Frozen", "SUP10", 1.99, "1kg"),
    ("Margherita Pizza", "Frozen", "SUP10", 5.99, "400g"),
    ("Vanilla Ice Cream", "Frozen", "SUP10", 4.99, "1L"),
    ("Veggie Burgers", "Frozen", "SUP10", 6.49, "4pk"),
    ("Dish Soap", "Household", "SUP09", 2.99, "750ml"),
    ("Laundry Detergent", "Household", "SUP09", 11.99, "2L"),
    ("Paper Towels", "Household", "SUP09", 7.99, "6pk"),
    ("Trash Bags", "Household", "SUP09", 6.49, "30pk"),
    ("Hand Soap", "Household", "SUP09", 3.29, "500ml"),
]

PRODUCTS = [
    {"sku": f"P{i:03d}", "name": n, "category": c, "supplierId": s, "price": p, "unit": u}
    for i, (n, c, s, p, u) in enumerate(PRODUCTS_RAW, start=1)
]
BY_NAME = {p["name"]: p for p in PRODUCTS}   # handy lookup: name -> product


def sku(name):
    return BY_NAME[name]["sku"]


# "X is a substitute for Y" (one row per direction)
SUBSTITUTES = [
    ("Almond Milk", "Oat Milk"), ("Oat Milk", "Almond Milk"),
    ("Coconut Milk", "Oat Milk"),
    ("Classic Peanut Butter", "Premium Almond Butter"),          # Story 3
    ("Greek Yogurt", "Soy Yogurt"), ("Soy Yogurt", "Greek Yogurt"),
    ("Whole Wheat Bread", "Sourdough Loaf"), ("Sourdough Loaf", "Whole Wheat Bread"),
    ("Tortilla Chips", "Sea Salt Chips"), ("Sea Salt Chips", "Tortilla Chips"),
    ("Apple Juice", "Orange Juice"), ("Orange Juice", "Apple Juice"),
    ("Rolled Oats", "Organic Granola"),
]

PROMOTIONS = [  # promoId, name, discountPct, start, end, region, [product names]
    ("PR01", "Autumn Savings", 20, date(2026, 9, 1), date(2026, 10, 31), "South",
     ["Free-Range Eggs", "Orange Juice", "Bananas", "Sourdough Loaf"]),          # Story 2
    ("PR02", "Holiday Kickoff", 15, date(2026, 11, 15), date(2026, 12, 31), "North",
     ["Cola", "Vanilla Ice Cream", "Butter Croissants"]),
    ("PR03", "Back to School", 10, date(2026, 9, 1), date(2026, 9, 30), "West",
     ["Bagels", "Granola Bars", "Apple Juice"]),
]

BUSINESS_RULES = [  # ruleId, name, description, threshold
    ("BR-SUPPLIER-RELIABILITY", "Supplier reliability",
     "A supplier is unreliable if its on-time delivery rate is below the threshold.", 0.8),
    ("BR-STOCK-RISK", "Stock-out risk",
     "A product is at stock-out risk in a store if its stock is below the reorder level "
     "AND its supplier is unreliable (see BR-SUPPLIER-RELIABILITY).", None),
    ("BR-PRICE-COMPLAINT", "Price complaint",
     "A product has a price problem if at least <threshold> reviews rated 2 stars or less "
     "mention price.", 3),
]

# Which categories each segment likes more (used to make buying realistic)
SEGMENT_PREFS = {
    "Health-Conscious": {"Dairy Alternatives": 5, "Produce": 4},
    "Budget Shopper": {"Pantry": 3, "Household": 3},
    "Family": {"Dairy": 3, "Bakery": 3, "Snacks": 3},
    "Premium": {"Beverages": 3, "Frozen": 3},
}

# ======================================================================
# 2. CUSTOMERS (CRM system)
# ======================================================================


def make_customers(n=60):
    customers = []
    for i in range(1, n + 1):
        customers.append({
            "customerId": f"C{i:04d}",
            "name": fake.name(),
            "city": fake.city(),
            "joinedDate": fake.date_between(date(2023, 1, 1), date(2026, 8, 31)).isoformat(),
            "segment": random.choice([s[0] for s in SEGMENTS]),
            "homeStoreId": random.choice(STORES)[0],   # used only to generate orders
        })
    return customers


# ======================================================================
# 3. ORDERS + ORDER LINES (point-of-sale system)
# ======================================================================

STORE_REGION = {s[0]: s[3] for s in STORES}
STORY2_OUT_OF_STOCK = {sku("Free-Range Eggs"), sku("Orange Juice")}


def active_discount(product_sku, region, day):
    """Return the discount % if a promotion applies to this product/region/day."""
    for _pid, _name, pct, start, end, promo_region, names in PROMOTIONS:
        if promo_region == region and start <= day <= end and product_sku in {sku(n) for n in names}:
            return pct
    return 0


def pick_products(segment, region, day):
    """Choose 1-5 different products, weighted by the customer's segment."""
    prefs = SEGMENT_PREFS[segment]
    candidates, weights = [], []
    for p in PRODUCTS:
        # Story 2: from Nov 1 the two products are out of stock in the South,
        # so nobody there can buy them.
        if region == "South" and day.month == 11 and p["sku"] in STORY2_OUT_OF_STOCK:
            continue
        w = prefs.get(p["category"], 1)
        if active_discount(p["sku"], region, day):
            w *= 3          # promotions make products more popular
        candidates.append(p)
        weights.append(w)
    k = random.randint(1, 5)
    chosen = set()
    while len(chosen) < k:
        chosen.add(random.choices(range(len(candidates)), weights)[0])
    return [candidates[i] for i in chosen]


def make_orders(customers):
    # How busy each region is per month. Story 2: South is busy during the
    # promotion (Sep, Oct) and quiet after it (Nov).
    monthly_factor = {
        ("South", 9): 1.3, ("South", 10): 1.3, ("South", 11): 0.7,
    }
    base_orders_per_store_month = 20

    by_store = {}
    for c in customers:
        by_store.setdefault(c["homeStoreId"], []).append(c)

    orders, lines = [], []
    n = 0
    for store_id, _name, _city, region in STORES:
        for month in (9, 10, 11):
            count = round(base_orders_per_store_month * monthly_factor.get((region, month), 1.0))
            for _ in range(count):
                n += 1
                cust = random.choice(by_store[store_id])
                day = date(2026, month, random.randint(1, 30))
                order_id = f"O{n:05d}"
                total = 0.0
                for p in pick_products(cust["segment"], region, day):
                    qty = random.randint(1, 3)
                    unit_price = round(p["price"] * (1 - active_discount(p["sku"], region, day) / 100), 2)
                    total += qty * unit_price
                    lines.append({"orderId": order_id, "sku": p["sku"], "qty": qty, "unitPrice": unit_price})
                orders.append({
                    "orderId": order_id, "customerId": cust["customerId"], "storeId": store_id,
                    "date": day.isoformat(), "total": round(total, 2),
                })
    return orders, lines


# ======================================================================
# 4. INVENTORY (warehouse system) - the current stock snapshot
# ======================================================================

def make_inventory():
    rows = []
    for store_id, *_ in STORES:
        for p in PRODUCTS:
            rows.append({"storeId": store_id, "sku": p["sku"],
                         "qty": random.randint(40, 150), "reorderLevel": random.choice([20, 25, 30])})

    def set_stock(store_id, product_name, qty, reorder):
        for r in rows:
            if r["storeId"] == store_id and r["sku"] == sku(product_name):
                r["qty"], r["reorderLevel"] = qty, reorder

    # Story 1: Oat Milk almost gone in East; Organic Spinach low in South.
    # (both supplied by unreliable GreenFarm -> real risk)
    set_stock("S04", "Oat Milk", 4, 25)
    set_stock("S02", "Organic Spinach", 6, 20)
    # A "decoy": low stock but from a RELIABLE supplier -> NOT a risk,
    # because a delivery will arrive on time. Shows why the rule needs both parts.
    set_stock("S01", "Greek Yogurt", 8, 20)
    # Story 2: out of stock in both South stores
    for store_id in ("S02", "S03"):
        set_stock(store_id, "Free-Range Eggs", 0, 25)
        set_stock(store_id, "Orange Juice", 0, 25)
    return rows


# ======================================================================
# 5. SHIPMENTS (logistics system)
# ======================================================================

def is_late(supplier_id, i):
    """Deterministic lateness patterns so on-time rates are exact."""
    if supplier_id == "SUP03":          # GreenFarm: 3 of every 5 late = 60% late
        return i % 5 in (0, 1, 2)
    if supplier_id == "SUP07":          # HarvestBox: 1 of every 7 late (~86% on time)
        return i % 7 == 0
    return i % 12 == 0                  # everyone else: ~92% on time


def make_shipments():
    shipments, items = [], []
    n = 0
    supplier_counter = {}
    for supplier_id, *_ in SUPPLIERS:
        supplied = [p for p in PRODUCTS if p["supplierId"] == supplier_id]
        for s_idx, (store_id, *_rest) in enumerate(STORES):
            # Each supplier delivers to each store every 42 days (6 weeks).
            expected = START + timedelta(days=s_idx * 3 + SUPPLIERS.index(
                next(x for x in SUPPLIERS if x[0] == supplier_id)))
            while expected <= END:
                n += 1
                i = supplier_counter.get(supplier_id, 0)
                supplier_counter[supplier_id] = i + 1
                delay = random.randint(3, 8) if supplier_id == "SUP03" and is_late(supplier_id, i) \
                    else (random.randint(1, 2) if is_late(supplier_id, i) else 0)
                shipment_id = f"SH{n:04d}"
                shipments.append({
                    "shipmentId": shipment_id, "supplierId": supplier_id, "storeId": store_id,
                    "expectedDate": expected.isoformat(),
                    "deliveredDate": (expected + timedelta(days=delay)).isoformat(),
                    "delayDays": delay,
                })
                for p in supplied:
                    items.append({"shipmentId": shipment_id, "sku": p["sku"], "qty": random.randint(20, 60)})
                expected += timedelta(days=42)
    return shipments, items


# ======================================================================
# 6. REVIEWS (reviews app) - free text = unstructured data
# ======================================================================

GOOD = ["Love it, buy it every week.", "Great quality, fresh every time.",
        "Great value for the price!", "Exactly what I needed.", "My family loves this."]
OK = ["It's fine, nothing special.", "Decent, but I've had better.", "Average quality."]
BAD = ["Arrived damaged.", "Not fresh, had to throw it away.", "Taste was off this time.",
       "Packaging was leaking."]
PRICE_COMPLAINTS = [
    "Way too expensive for the size.", "Overpriced compared to other brands.",
    "Good taste but the price is ridiculous.", "Not worth the price at all.",
    "Too pricey, switching to a cheaper option.", "Expensive for what you get.",
]


def make_reviews(orders, lines):
    order_info = {o["orderId"]: o for o in orders}
    bought = [(order_info[l["orderId"]]["customerId"], l["sku"], order_info[l["orderId"]]["date"])
              for l in lines]
    reviews = []

    def add(customer_id, product_sku, rating, text, day):
        reviews.append({"reviewId": f"R{len(reviews) + 1:04d}", "customerId": customer_id,
                        "sku": product_sku, "rating": rating, "text": text, "date": day})

    # Normal background reviews (people review things they bought)
    almond_butter = sku("Premium Almond Butter")
    for cust, prod, day in random.sample(bought, 45):
        if prod == almond_butter:
            continue
        rating = random.choices([1, 2, 3, 4, 5], [5, 7, 15, 35, 38])[0]
        text = random.choice(BAD if rating <= 2 else OK if rating == 3 else GOOD)
        add(cust, prod, rating, text, day)

    # Story 3: Premium Almond Butter - 6 price complaints + 2 happy reviews
    buyers = [b for b in bought if b[1] == almond_butter] or bought
    for text in PRICE_COMPLAINTS:
        cust, _, day = random.choice(buyers)
        add(cust, almond_butter, random.choice([1, 2]), text, day)
    for text in ["Delicious and creamy, a real treat.", "Best almond butter I've tried."]:
        cust, _, day = random.choice(buyers)
        add(cust, almond_butter, 5, text, day)

    # Decoy: Cold Brew has only 2 price complaints -> below threshold (3), no alert
    cold_brew = sku("Cold Brew Coffee")
    for text in ["A bit expensive.", "Overpriced for a 1L bottle."]:
        cust, _, day = random.choice(bought)
        add(cust, cold_brew, 2, text, day)
    return reviews


# ======================================================================
# 7. WRITE EVERYTHING TO CSV
# ======================================================================

def write_csv(filename, rows, columns=None):
    DATA_DIR.mkdir(exist_ok=True)
    columns = columns or list(rows[0].keys())
    with open(DATA_DIR / filename, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(f"  {filename:<24} {len(rows):>5} rows")


def main():
    customers = make_customers()
    orders, lines = make_orders(customers)
    inventory = make_inventory()
    shipments, shipment_items = make_shipments()
    reviews = make_reviews(orders, lines)

    print("Writing CSV files to /data ...")
    write_csv("regions.csv", [{"name": r} for r in REGIONS])
    write_csv("stores.csv", [dict(zip(["storeId", "name", "city", "region"], s)) for s in STORES])
    write_csv("segments.csv", [dict(zip(["name", "description"], s)) for s in SEGMENTS])
    write_csv("suppliers.csv", [dict(zip(["supplierId", "name", "country"], s)) for s in SUPPLIERS])
    write_csv("products.csv", PRODUCTS)
    write_csv("substitutes.csv", [{"sku": sku(a), "substituteForSku": sku(b)} for a, b in SUBSTITUTES])
    write_csv("customers.csv", customers, ["customerId", "name", "city", "joinedDate", "segment"])
    write_csv("orders.csv", orders)
    write_csv("order_items.csv", lines)
    write_csv("inventory.csv", inventory)
    write_csv("shipments.csv", shipments)
    write_csv("shipment_items.csv", shipment_items)
    write_csv("reviews.csv", reviews)
    write_csv("promotions.csv", [
        {"promoId": p[0], "name": p[1], "discountPct": p[2], "startDate": p[3].isoformat(),
         "endDate": p[4].isoformat(), "region": p[5]} for p in PROMOTIONS])
    write_csv("promotion_products.csv", [
        {"promoId": p[0], "sku": sku(n)} for p in PROMOTIONS for n in p[6]])
    write_csv("business_rules.csv", [
        dict(zip(["ruleId", "name", "description", "threshold"], r)) for r in BUSINESS_RULES])

    # ---- Quick proof that the stories are in the data -------------------
    print("\nSanity check of the planted stories:")
    for sid, name, _ in SUPPLIERS:
        mine = [s for s in shipments if s["supplierId"] == sid]
        on_time = sum(1 for s in mine if s["delayDays"] == 0) / len(mine)
        if sid in ("SUP03", "SUP07", "SUP01"):
            print(f"  Story 1: {name:<20} on-time rate = {on_time:.0%} ({len(mine)} shipments)")
    for month in (9, 10, 11):
        rev = sum(o["total"] for o in orders
                  if STORE_REGION[o["storeId"]] == "South" and int(o["date"][5:7]) == month)
        print(f"  Story 2: South revenue, month {month:>2} = ${rev:,.2f}")
    n_complaints = sum(1 for r in reviews if r["sku"] == sku("Premium Almond Butter") and r["rating"] <= 2)
    print(f"  Story 3: Premium Almond Butter low-star reviews = {n_complaints}")


if __name__ == "__main__":
    main()

"""Fictional ShopEase data. All dates assume DEMO_TODAY = 2026-12-31 (a Thursday).

Orders are chosen to sit on policy boundaries, so they make useful eval cases.
"""

from datetime import date

CUSTOMERS = [
    ("CUS-001", "Ali", "ali@example.com"),
    ("CUS-002", "Sara", "sara@example.com"),
    ("CUS-003", "Ahmed", "ahmed@example.com"),
    ("CUS-004", "Maria", "maria@example.com"),
    ("CUS-005", "Daniel", "daniel@example.com"),
    ("CUS-006", "Priya", "priya@example.com"),
]

# id, name, category, description, price, stock, warranty_months, return_rule
PRODUCTS = [
    ("PRD-001", "Sony WH-1000XM5", "headphones",
     "Over-ear wireless headphones with noise cancelling.", "349.00", 24, 12, "standard"),
    ("PRD-002", "Logitech MX Keys", "keyboards",
     "Full-size wireless keyboard with backlit keys.", "109.00", 40, 12, "standard"),
    ("PRD-003", "Dell XPS 15", "laptops",
     "15-inch laptop with 16 GB RAM and a 512 GB SSD.", "1799.00", 6, 24, "standard"),
    ("PRD-004", "Apple AirPods Pro", "headphones",
     "In-ear wireless earbuds with noise cancelling.", "249.00", 31, 12, "hygiene"),
    ("PRD-005", "JBL Tune 520BT", "headphones",
     "On-ear wireless headphones, budget range.", "49.00", 0, 12, "standard"),
    ("PRD-006", "Keychron K2", "keyboards",
     "Compact wireless mechanical keyboard.", "89.00", 15, 12, "standard"),
    ("PRD-007", "Lenovo ThinkPad E14", "laptops",
     "14-inch business laptop with 16 GB RAM and a 512 GB SSD.", "899.00", 11, 24, "standard"),
    ("PRD-008", "Philips Airfryer XL", "appliances",
     "6.2-litre air fryer with digital controls.", "159.00", 18, 24, "standard"),
    ("PRD-009", "Breville Barista Express", "appliances",
     "Espresso machine with built-in grinder.", "699.00", 4, 24, "standard"),
    ("PRD-010", "Anker 65W USB-C Charger", "accessories",
     "Compact two-port wall charger.", "45.00", 120, 6, "standard"),
    ("PRD-011", "USB-C Cable 2m", "accessories",
     "Braided charging cable, 100 W.", "15.00", 300, 6, "standard"),
    ("PRD-012", "Clearance Laptop Sleeve 14in", "accessories",
     "Padded sleeve, discontinued colour. Final sale.", "9.00", 7, 6, "final_sale"),
]

D = date
# id, customer, status, tracking, address, ordered, expected, delivered, [(product, qty, price)]
ORDERS = [
    # Delayed: expected yesterday.
    ("ORD-1024", "CUS-001", "delayed", "In transit", "12 Garden Road, Springfield",
     D(2026, 12, 23), D(2026, 12, 30), None, [("PRD-001", 1, "349.00")]),
    # Delivered 3 days ago: inside the return window.
    ("ORD-1025", "CUS-002", "delivered", "Delivered", "4 Lake View, Riverton",
     D(2026, 12, 22), D(2026, 12, 28), D(2026, 12, 28), [("PRD-006", 1, "89.00")]),
    # Processing: can still be cancelled or readdressed.
    ("ORD-1026", "CUS-003", "processing", "Preparing for dispatch", "88 Hill Street, Lakewood",
     D(2026, 12, 30), D(2027, 1, 6), None, [("PRD-007", 1, "899.00"), ("PRD-010", 1, "45.00")]),
    # Delivered 20 days ago: outside the return window.
    ("ORD-1027", "CUS-001", "delivered", "Delivered", "12 Garden Road, Springfield",
     D(2026, 12, 7), D(2026, 12, 11), D(2026, 12, 11), [("PRD-002", 1, "109.00")]),
    # Delivered exactly 14 days ago: last eligible day.
    ("ORD-1028", "CUS-002", "delivered", "Delivered", "4 Lake View, Riverton",
     D(2026, 12, 11), D(2026, 12, 17), D(2026, 12, 17), [("PRD-008", 1, "159.00")]),
    # Delivered 15 days ago: one day too late.
    ("ORD-1029", "CUS-004", "delivered", "Delivered", "31 Station Lane, Fairview",
     D(2026, 12, 10), D(2026, 12, 16), D(2026, 12, 16), [("PRD-001", 1, "349.00")]),
    # Delivered yesterday: inside the 48-hour damage reporting window.
    ("ORD-1030", "CUS-005", "delivered", "Delivered", "7 Mill Close, Georgetown",
     D(2026, 12, 23), D(2026, 12, 30), D(2026, 12, 30), [("PRD-003", 1, "1799.00")]),
    # Hygiene item: returnable only while sealed.
    ("ORD-1031", "CUS-004", "delivered", "Delivered", "31 Station Lane, Fairview",
     D(2026, 12, 18), D(2026, 12, 24), D(2026, 12, 24), [("PRD-004", 1, "249.00")]),
    # Final sale item next to a returnable one.
    ("ORD-1032", "CUS-006", "delivered", "Delivered", "19 Orchard Way, Madison",
     D(2026, 12, 17), D(2026, 12, 23), D(2026, 12, 23),
     [("PRD-010", 1, "45.00"), ("PRD-012", 1, "9.00")]),
    # Shipped and on time: too late to cancel or readdress.
    ("ORD-1033", "CUS-006", "shipped", "Left regional depot", "19 Orchard Way, Madison",
     D(2026, 12, 28), D(2027, 1, 4), None, [("PRD-009", 1, "699.00")]),
    # Marked delivered 2 days ago; ticket TKT-1003 says it never arrived.
    ("ORD-1034", "CUS-003", "delivered", "Delivered, left at front door",
     "88 Hill Street, Lakewood", D(2026, 12, 22), D(2026, 12, 29), D(2026, 12, 29),
     [("PRD-011", 2, "15.00")]),
    # More than 5 business days late: qualifies for a lost-parcel investigation.
    ("ORD-1035", "CUS-005", "delayed", "No scan since 18 December", "7 Mill Close, Georgetown",
     D(2026, 12, 14), D(2026, 12, 18), None, [("PRD-006", 1, "89.00")]),
    ("ORD-1036", "CUS-001", "cancelled", "Cancelled before dispatch",
     "12 Garden Road, Springfield", D(2026, 12, 15), D(2026, 12, 21), None,
     [("PRD-011", 1, "15.00")]),
    # Out of the return window, but well inside the 24-month warranty.
    ("ORD-1037", "CUS-004", "delivered", "Delivered", "31 Station Lane, Fairview",
     D(2026, 3, 2), D(2026, 3, 6), D(2026, 3, 6), [("PRD-007", 1, "899.00")]),
    # Accessory bought 8 months ago: the 6-month warranty has expired.
    ("ORD-1038", "CUS-002", "delivered", "Delivered", "4 Lake View, Riverton",
     D(2026, 4, 20), D(2026, 4, 24), D(2026, 4, 24), [("PRD-010", 1, "45.00")]),
]

# id, customer, order, issue, status, priority, escalated, created, [(author, body)]
TICKETS = [
    ("TKT-1001", "CUS-001", "ORD-1024", "Delayed delivery", "open", "normal", False,
     D(2026, 12, 30), [("customer", "My headphones were due today and have not arrived.")]),
    ("TKT-1002", "CUS-002", "ORD-1025", "Refund request", "pending", "normal", True,
     D(2026, 12, 29), [("customer", "I would like to return the keyboard for a refund."),
                       ("human", "Thanks Sara, we are reviewing your request.")]),
    ("TKT-1003", "CUS-003", "ORD-1034", "Marked delivered but not received", "open", "high", True,
     D(2026, 12, 30), [("customer", "Tracking says delivered but there is no parcel.")]),
    ("TKT-1004", "CUS-006", None, "Question about warranty registration", "resolved", "normal",
     False, D(2026, 12, 10),
     [("customer", "Do I need to register my warranty?"),
      ("human", "No, your order confirmation is enough.")]),
]

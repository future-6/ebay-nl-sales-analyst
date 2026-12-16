"""Generate 500 realistic synthetic eBay Orders Report rows for demo & testing."""

from __future__ import annotations

import argparse
import csv
import random
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.schema import EBAY_82_COLUMNS  # noqa: E402

DEFAULT_OUTPUT_PATH = PROJECT_ROOT / "sample_data" / "demo_ebay_orders.csv"

# (Item Title, Custom Label SKU, Base Unit Price, Shipping Options)
CATALOG_ITEMS: List[Tuple[str, str, float, List[float]]] = [
    # Apparel
    ("Patagonia Better Sweater Fleece Jacket Men's Large", "APP-JKT-001", 89.99, [0.00, 7.99]),
    ("Nike Sportswear Club Pullover Hoodie Black Medium", "APP-HDY-002", 44.50, [0.00, 5.99]),
    ("Levi's 501 Original Fit Denim Jeans 32x32", "APP-JNS-003", 52.00, [5.99, 7.99]),
    ("Carhartt Relaxed Fit Heavyweight Cotton T-Shirt", "APP-TEE-004", 24.99, [0.00, 4.99]),
    ("North Face Venture 2 Waterproof Rain Parka", "APP-JKT-005", 109.00, [0.00, 9.99]),
    ("Lululemon Align High-Rise Leggings 25-inch", "APP-LEG-006", 68.00, [0.00, 5.99]),
    ("Ralph Lauren Classic Fit Oxford Polo Shirt", "APP-PLO-007", 39.99, [4.99, 6.99]),
    # Footwear
    ("Nike Air Max 90 Men's Running Sneakers White/Grey", "FTW-SNK-101", 114.99, [0.00, 11.99]),
    ("Adidas Ultraboost Light Running Shoes Size 10", "FTW-SNK-102", 129.00, [0.00, 12.99]),
    ("Timberland 6-Inch Premium Waterproof Work Boots", "FTW-BOT-103", 149.99, [0.00, 14.99]),
    ("Birkenstock Arizona Soft Footbed Leather Sandals", "FTW-SND-104", 94.50, [6.99, 8.99]),
    ("New Balance 574 Core Casual Sneakers Navy", "FTW-SNK-105", 79.99, [0.00, 9.99]),
    ("UGG Tasman Slipper Suede Chestnut Size 8", "FTW-SLP-106", 99.00, [0.00, 9.99]),
    # Electronics
    ("Sony WH-1000XM5 Wireless Noise Canceling Headphones", "ELC-AUD-201", 279.99, [0.00, 9.99]),
    ("Apple AirPods Pro 2nd Gen USB-C Charging Case", "ELC-AUD-202", 189.00, [0.00]),
    ("Logitech MX Master 3S Wireless Ergonomic Mouse", "ELC-CMP-203", 84.99, [0.00, 5.99]),
    ("Keychron K2 Wireless Mechanical Keyboard RGB", "ELC-CMP-204", 74.50, [6.99, 9.99]),
    ("Anker 737 PowerCore 24K Portable USB-C Charger", "ELC-TCH-205", 99.99, [0.00, 5.99]),
    ("JBL Flip 6 Portable Waterproof Bluetooth Speaker", "ELC-AUD-206", 94.99, [0.00, 7.99]),
    ("Samsung T7 Shield 1TB Portable External SSD", "ELC-CMP-207", 89.99, [0.00, 4.99]),
    # Accessories
    ("Osprey Daylite Plus Commuter Backpack 20L", "ACC-BAG-301", 59.99, [0.00, 7.99]),
    ("Ray-Ban Wayfarer Classic Polarized Sunglasses", "ACC-GLS-302", 124.00, [0.00, 5.99]),
    ("Bellroy Slim Sleeve Leather Bifold Wallet", "ACC-WLT-303", 64.99, [0.00, 4.99]),
    ("Casio G-Shock DW5600E Digital Sports Watch", "ACC-WTC-304", 49.99, [0.00, 4.99]),
    ("YETI Rambler 26 oz Insulated Bottle with Cap", "ACC-TRV-305", 34.99, [5.99, 6.99]),
    ("Fjallraven Kanken Classic Laptop Backpack", "ACC-BAG-306", 74.99, [0.00, 7.99]),
    # Home & Garden
    ("Breville Bambino Compact Espresso Coffee Maker", "HOM-KIT-401", 249.99, [0.00, 14.99]),
    ("Ninja AF101 4-Quart Digital Air Fryer", "HOM-KIT-402", 79.99, [0.00, 11.99]),
    ("Lodge 12-Inch Seasoned Cast Iron Skillet", "HOM-KIT-403", 32.99, [6.99, 9.99]),
    ("Levoit Core 300 HEPA Air Purifier Home", "HOM-APP-404", 89.99, [0.00, 9.99]),
    ("Pendleton Sherpa Fleece Throw Blanket Queen", "HOM-BED-405", 54.99, [0.00, 7.99]),
    ("Fellow Stagg EKG Electric Gooseneck Kettle", "HOM-KIT-406", 139.00, [0.00, 9.99]),
    # Collectibles
    ("Pokemon Scarlet & Violet 151 Booster Bundle Sealed", "COL-TRD-501", 42.99, [4.99, 6.99]),
    ("LEGO Star Wars Millennium Falcon 75375 Set", "COL-FIG-502", 74.99, [0.00, 9.99]),
    ("Funko Pop Animation Vinyl Figure Limited Edition", "COL-FIG-503", 28.99, [4.99, 5.99]),
]

US_DESTINATIONS: List[Tuple[str, str, str, float]] = [
    ("Los Angeles", "CA", "90001", 0.095),
    ("San Diego", "CA", "92101", 0.0775),
    ("Austin", "TX", "78701", 0.0825),
    ("Houston", "TX", "77002", 0.0825),
    ("New York", "NY", "10001", 0.08875),
    ("Brooklyn", "NY", "11201", 0.08875),
    ("Miami", "FL", "33101", 0.07),
    ("Orlando", "FL", "32801", 0.065),
    ("Seattle", "WA", "98101", 0.1025),
    ("Chicago", "IL", "60601", 0.1025),
    ("Philadelphia", "PA", "19102", 0.08),
    ("Columbus", "OH", "43215", 0.075),
    ("Atlanta", "GA", "30303", 0.089),
    ("Charlotte", "NC", "28202", 0.0725),
    ("Phoenix", "AZ", "85001", 0.086),
    ("Boston", "MA", "02108", 0.0625),
    ("Denver", "CO", "80202", 0.0881),
    ("Newark", "NJ", "07102", 0.06625),
    ("Richmond", "VA", "23219", 0.06),
]

INTL_DESTINATIONS: List[Tuple[str, str, str, str, float]] = [
    ("Toronto", "ON", "M5V 2T6", "Canada", 0.13),
    ("Vancouver", "BC", "V6B 1A1", "Canada", 0.12),
    ("London", "London", "SW1A 1AA", "United Kingdom", 0.20),
    ("Berlin", "BE", "10115", "Germany", 0.19),
    ("Sydney", "NSW", "2000", "Australia", 0.10),
]

DOMESTIC_SHIPPING_SERVICES: List[str] = [
    "USPS Ground Advantage",
    "USPS Ground Advantage",
    "USPS Priority Mail",
    "UPS Ground",
    "FedEx Home Delivery",
]

PAYMENT_METHODS: List[str] = [
    "eBay Managed Payments",
    "PayPal",
    "Apple Pay",
    "Google Pay",
    "Credit Card",
]

FIRST_NAMES = ["Alex", "Jordan", "Taylor", "Morgan", "Casey", "Riley", "Sam", "Jamie", "Drew", "Avery"]
LAST_NAMES = ["Placeholder", "Sampleton", "Testman", "Example", "Demouser", "Mock", "Synthetic", "Faker"]


def _fmt_ebay_date(d: date) -> str:
    """Format date in typical eBay CSV style (e.g., Dec-15-26)."""
    return d.strftime("%b-%d-%y")


def _fmt_currency(amount: float) -> str:
    return f"${amount:,.2f}"


def generate_demo_csv(
    output_path: Path | str = DEFAULT_OUTPUT_PATH,
    num_rows: int = 500,
    seed: int = 42,
) -> Path:
    """Create a synthetic 82-column eBay Orders Report CSV with metadata rows at top."""
    rng = random.Random(seed)
    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    today = date.today()
    # Distribute orders across the past 12 months with slight seasonal bump in Nov/Dec
    rows: List[List[str]] = []

    used_item_numbers = set()
    # Pre-generate item numbers per catalog SKU so SKUs consistently map to Item Numbers
    sku_to_item_num: Dict[str, str] = {}
    for _, sku, _, _ in CATALOG_ITEMS:
        while True:
            num = str(rng.randint(285000000000, 289999999999))
            if num not in used_item_numbers:
                used_item_numbers.add(num)
                sku_to_item_num[sku] = num
                break

    # Build order batches (about 90% single-item orders, 10% two-item orders)
    generated = 0
    order_seq = 10001
    sales_rec = 5001

    while generated < num_rows:
        items_in_order = 2 if (generated + 2 <= num_rows and rng.random() < 0.12) else 1
        order_number = f"14-{rng.randint(10000, 99999)}-{order_seq}"
        order_seq += 1

        days_ago = rng.randint(0, 360)
        sale_dt = today - timedelta(days=days_ago)
        paid_dt = sale_dt + timedelta(days=rng.choice([0, 0, 0, 1]))
        ship_by_dt = paid_dt + timedelta(days=2)
        shipped_dt = paid_dt + timedelta(days=rng.choice([0, 1, 1, 2, 3]))
        min_est_dt = shipped_dt + timedelta(days=2)
        max_est_dt = shipped_dt + timedelta(days=6)

        is_intl = rng.random() < 0.08
        if is_intl:
            city, state, zip_code, country, tax_rate = rng.choice(INTL_DESTINATIONS)
            shipping_service = "eBay International Shipping"
            is_intl_flag = "Yes"
        else:
            city, state, zip_code, tax_rate = rng.choice(US_DESTINATIONS)
            country = "United States"
            shipping_service = rng.choice(DOMESTIC_SHIPPING_SERVICES)
            is_intl_flag = "No"

        fname = rng.choice(FIRST_NAMES)
        lname = rng.choice(LAST_NAMES)
        buyer_name = f"{fname} {lname}"
        buyer_username = f"{fname.lower()}_{lname.lower()}_{rng.randint(10, 999)}"
        buyer_email = f"{buyer_username}@example.invalid"
        street_addr = f"{rng.randint(100, 9999)} Placeholder Ave"
        apt = f"Apt {rng.randint(1, 40)}" if rng.random() < 0.25 else ""
        phone = f"555-01{rng.randint(10, 99)}"
        payment_method = rng.choice(PAYMENT_METHODS)
        tracking_num = f"9400111899{rng.randint(1000000000, 9999999999)}"

        chosen_items = rng.sample(CATALOG_ITEMS, k=items_in_order)
        for title, sku, unit_price, ship_opts in chosen_items:
            qty = rng.choices([1, 2, 3], weights=[0.84, 0.12, 0.04])[0]
            price_jitter = rng.uniform(0.92, 1.08)
            sold_for = round(unit_price * price_jitter * qty, 2)
            shipping = round(rng.choice(ship_opts) + (8.00 if is_intl else 0.0), 2)
            ebay_tax = round((sold_for + shipping) * tax_rate, 2)
            total_price = round(sold_for + shipping + ebay_tax, 2)
            promoted = "Yes" if rng.random() < 0.34 else "No"
            item_number = sku_to_item_num[sku]
            txn_id = str(rng.randint(2400000000000, 2999999999999))

            row_dict: Dict[str, str] = {col: "" for col in EBAY_82_COLUMNS}
            row_dict.update(
                {
                    "Sales Record Number": str(sales_rec),
                    "Order Number": order_number,
                    "Buyer Username": buyer_username,
                    "Buyer Name": buyer_name,
                    "Buyer Email": buyer_email,
                    "Buyer Note": "Please leave at front porch" if rng.random() < 0.08 else "",
                    "Buyer Address 1": street_addr,
                    "Buyer Address 2": apt,
                    "Buyer City": city,
                    "Buyer State": state,
                    "Buyer Zip": zip_code,
                    "Buyer Country": country,
                    "Buyer Tax Identifier Name": "",
                    "Buyer Tax Identifier Value": "",
                    "Ship To Name": buyer_name,
                    "Ship To Phone": phone,
                    "Ship To Address 1": street_addr,
                    "Ship To Address 2": apt,
                    "Ship To City": city,
                    "Ship To State": state,
                    "Ship To Zip": zip_code,
                    "Ship To Country": country,
                    "Item Number": item_number,
                    "Item Title": title,
                    "Custom Label": sku,
                    "Sold Via Promoted Listings": promoted,
                    "Quantity": str(qty),
                    "Sold For": _fmt_currency(sold_for),
                    "Shipping And Handling": _fmt_currency(shipping),
                    "Item Location": "Portland, OR",
                    "Item Zip Code": "97201",
                    "Item Country": "United States",
                    "eBay Collect And Remit Tax Rate": f"{tax_rate * 100:.2f}%",
                    "eBay Collect And Remit Tax Type": "Sales Tax" if not is_intl else "VAT/GST",
                    "eBay Reference Name": "eBay-Tax",
                    "eBay Reference Value": f"REF-{sales_rec}",
                    "Tax Status": "eBay Collect and Remit",
                    "Seller Collected Tax": "$0.00",
                    "eBay Collected Tax": _fmt_currency(ebay_tax),
                    "Electronic Waste Recycling Fee": "$0.00",
                    "Mattress Recycling Fee": "$0.00",
                    "Battery Recycling Fee": "$0.00",
                    "White Goods Disposal Tax": "$0.00",
                    "Tire Recycling Fee": "$0.00",
                    "Additional Fee": "$0.00",
                    "Lumber Fee": "$0.00",
                    "Prepaid Wireless Fee": "$0.00",
                    "Road Improvement And Food Delivery Fee": "$0.00",
                    "eBay Collected Charges": "$0.00",
                    "Total Price": _fmt_currency(total_price),
                    "eBay Collected Tax and Fees Included in Total": "Yes",
                    "Payment Method": payment_method,
                    "Sale Date": _fmt_ebay_date(sale_dt),
                    "Paid On Date": _fmt_ebay_date(paid_dt),
                    "Ship By Date": _fmt_ebay_date(ship_by_dt),
                    "Minimum Estimated Delivery Date": _fmt_ebay_date(min_est_dt),
                    "Maximum Estimated Delivery Date": _fmt_ebay_date(max_est_dt),
                    "Shipped On Date": _fmt_ebay_date(shipped_dt),
                    "Feedback Left": "Yes" if rng.random() < 0.65 else "No",
                    "Feedback Received": "Yes" if rng.random() < 0.45 else "No",
                    "My Item Note": "",
                    "PayPal Transaction ID": "",
                    "Shipping Service": shipping_service,
                    "Tracking Number": tracking_num,
                    "Transaction ID": txn_id,
                    "Variation Details": "",
                    "Global Shipping Program": "No",
                    "Global Shipping Reference ID": "",
                    "Click And Collect": "No",
                    "Click And Collect Reference Number": "",
                    "eBay Plus": "Yes" if rng.random() < 0.15 else "No",
                    "Authenticity Verification Program": "Yes" if sku.startswith("FTW-SNK") and unit_price >= 110 else "No",
                    "Authenticity Verification Status": "Passed" if sku.startswith("FTW-SNK") and unit_price >= 110 else "",
                    "Authenticity Verification Outcome Reason": "",
                    "PSA Vault Program": "No",
                    "Vault Fulfillment Type": "",
                    "eBay Fulfillment Program": "No",
                    "Tax City": city,
                    "Tax State": state,
                    "Tax Zip": zip_code,
                    "Tax Country": country,
                    "eBay International Shipping": is_intl_flag,
                }
            )

            rows.append([row_dict[col] for col in EBAY_82_COLUMNS])
            sales_rec += 1
            generated += 1

    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["eBay-OrdersReport-Demo"])
        writer.writerow([])
        writer.writerow(EBAY_82_COLUMNS)
        writer.writerows(rows)

    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic 82-column eBay Orders CSV.")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Output CSV path (default: {DEFAULT_OUTPUT_PATH})",
    )
    parser.add_argument("-n", "--rows", type=int, default=500, help="Number of order rows to generate.")
    parser.add_argument("--seed", type=int, default=42, help="Random seed.")
    args = parser.parse_args()

    out = generate_demo_csv(output_path=args.output, num_rows=args.rows, seed=args.seed)
    print(f"Generated {args.rows} synthetic eBay order rows at: {out}")


if __name__ == "__main__":
    main()

# 🚀 ASOS Scraper

ASOS Scraper is a **free and open-source** scraper that gets you **unlimited** detailed ASOS data for free.

## ✨ What Can I Get?

- 🛍️ **Full details of 140,000+ products** — price, was-price, stock and seller per size, SKU & EAN, description, materials, care, rating, images & video
- 🔍 **Search and browse 740+ categories and 550+ brands** — price, gender, sale, discount, new-in, colour, brand & size filters, 4 sort orders
- ⭐ **Every review, even 6,000+ on one bestseller** — rating, title, text, fit & quality scores, photos, the AI summary and the rating breakdown
- 🌍 **237 countries, 14 stores** — each country's own prices, currency, sizes and language, plus live stock for 100 products in one call

## 👟 Example: A Full ASOS Product

```json
{
  "id": 204598957,
  "name": "adidas Originals Samba OG sneakers in white and black",
  "link": "https://www.asos.com/us/adidas-originals/adidas-originals-samba-og-sneakers-in-white-and-black/prd/204598957",
  "brand": { "id": 18, "name": "adidas Originals" },
  "gender": "Unisex",
  "product_type": { "id": 8606, "name": "Trainers" },
  "description": "Shoes by adidas Originals\n- Low-profile design\n- Lace-up fastening\n- Padded cuff…",
  "about": "Sole: 100% Rubber, Upper: 100% Polyurethane.",
  "price": { "current": 100, "previous": null, "currency": "USD", "is_marked_down": false },
  "is_in_stock": true,
  "saved_count": 571,
  "rating": {
    "average": 4.8,
    "count": 6127,
    "sub_ratings": [{ "name": "Comfort", "percent": 73, "min_label": "Uncomfortable", "max_label": "Comfortable" }]
  },
  "sizes": [
    { "size": "MENS 4 - WOMENS 5", "sku": "128083837", "ean": "191040929861", "is_in_stock": true },
    { "size": "MENS 5 - WOMENS 6", "sku": "128083839", "ean": "191040929939", "is_in_stock": false }
  ],
  "images": [{ "link": "https://images.asos-media.com/products/adidas-originals-samba-og-sneakers-in-white-and-black/204598957-1-white", "is_primary": true }],
  "other_colors": [{ "id": 204598715, "name": "adidas Originals Samba OG sneakers in black and white", "is_in_stock": false }],
  "country": "US",
  "currency": "USD"
}
```

*Trimmed for readability.*

## 🚀 Unlimited Free ASOS Data — Get It in 60 Seconds

1️⃣ Clone and install:
```bash
git clone https://github.com/omkarcloud/asos-scraper
cd asos-scraper
python -m pip install -r requirements.txt
```

2️⃣ Start the API:
```bash
python run.py
```

ASOS sits behind Akamai, but the scraper calls the same JSON endpoints ASOS's own pages call, over plain HTTP. Your own connection is all it needs: no proxy, no browser.

Want every request to leave through a proxy anyway? Set `ASOS_PROXY=http://user:pass@host:port`.

3️⃣ Get your first data:
```bash
curl "http://localhost:8000/products/details?product=204598957"
```

```json
{
  "id": 204598957,
  "name": "adidas Originals Samba OG sneakers in white and black",
  "link": "https://www.asos.com/us/adidas-originals/adidas-originals-samba-og-sneakers-in-white-and-black/prd/204598957",
  "brand": { "id": 18, "name": "adidas Originals" },
  "gender": "Unisex",
  "product_type": { "id": 8606, "name": "Trainers" },
  "about": "Sole: 100% Rubber, Upper: 100% Polyurethane.",
  "care_info": "Wipe clean with a damp cloth or sponge",
  "price": { "current": 100, "previous": null, "currency": "USD", "is_marked_down": false },
  "is_in_stock": true,
  "rating": { "average": 4.8, "count": 6127 },
  "sizes": [
    { "size": "MENS 4 - WOMENS 5", "sku": "128083837", "ean": "191040929861", "is_in_stock": true },
    { "size": "MENS 5 - WOMENS 6", "sku": "128083839", "ean": "191040929939", "is_in_stock": false }
  ],
  "country": "US",
  "currency": "USD"
}
```

All 10 endpoints are now live at `http://localhost:8000`.

## 📚 Endpoints

10 endpoints cover everything you need.

| Endpoint | Path | Returns |
|---|---|---|
| Product Details | `/products/details` | A full product: price, stock and seller per size, materials, rating |
| Search Suggestions | `/search/suggestions` | What ASOS suggests as you type, with result counts |
| Search Products | `/products/search` | Products with price, sale, colour, brand and size filters, 72 per page |
| Category Products | `/categories/products` | Any category or brand page, with the same filters and sorts |
| Product Reviews | `/products/reviews` | Every review with fit and quality scores, photos and AI summary |
| Bulk Products | `/products/bulk` | Live price and stock per size for 100 products at once |
| Similar Products | `/products/similar` | "You might also like" picks and what goes with a product |
| Brands / Categories / Countries | `/brands/list`, `/categories/list`, `/countries/list` | Every brand, category and country ASOS sells to, with their ids |

Every endpoint but Countries takes `country`: any of the 237 countries ASOS sells to, `us` by default. You get that store's prices, currency, sizes and language.

## 🔍 Exploring Parameters

The same API is hosted on Omkar Cloud, and its playground is the easiest place to try parameters and see raw responses. Once a request looks right, run it locally for **unlimited free** data.

1. [Try the endpoints in the playground](https://www.omkar.cloud/tools/asos-scraper/playground?utm_source=github&utm_medium=readme&utm_campaign=asos-scraper&utm_content=exploring-parameters). Every parameter is pre-filled, so you see real data in one click. No sign-up needed.
2. [Sign up free](https://www.omkar.cloud/auth/sign-up?redirect=/tools/asos-scraper/playground&utm_source=github&utm_medium=readme&utm_campaign=asos-scraper&utm_content=exploring-parameters-sign-up) for 1,000 calls every month, no credit card.
3. Open the **Code** tab, copy the code, replace `https://asos-scraper.omkar.cloud` with `http://localhost:8000` and drop the `API-Key` header. It now runs against your local API.

```python
import requests

# copied from the playground, host swapped for the local API
response = requests.get(
    "http://localhost:8000/products/details",
    params={"product": "204598957"},
)
print(response.json())
```

## 💬 Have Questions? We Have Answers.

You're a developer — we know how hard completing a project can be. So we offer full support: just message us and we'll reply ✅ with a solution within 1 working day.

[![Message Us on WhatsApp about ASOS Scraper](https://raw.githubusercontent.com/omkarcloud/assets/master/images/whatsapp-us.png)](https://www.omkar.cloud/l/asos-scraper-github-whatsapp)

[![Ask Us by Email about ASOS Scraper](https://raw.githubusercontent.com/omkarcloud/assets/master/images/ask-on-email.png)](mailto:happy.to.help@omkar.cloud?subject=Help%20with%20ASOS%20Scraper%20API&body=I%20need%20help%20using%20the%20ASOS%20Scraper%20API.)

## ⚡ Popular Scrapers by Omkar Cloud

- [**Google Maps Scraper (3,100+ GitHub Stars)**](https://github.com/omkarcloud/google-maps-scraper) — type "dentists in New York", get every business as a ready-to-call lead list: phones, emails, websites & reviews. Up to 100K free leads/month.
- [**G2 Scraper**](https://www.omkar.cloud/tools/g2-scraper) — G2 product details, ratings & AI-found contacts
- [**Website Email Contact Scraper**](https://www.omkar.cloud/tools/website-email-contact-scraper) — emails, phones & socials from any website
- [**AliExpress Scraper**](https://www.omkar.cloud/tools/aliexpress-scraper-api) — live product details, SKU variants, stock & shipping
- [**Booking Scraper**](https://www.omkar.cloud/tools/booking-scraper) — Booking.com hotels: prices, ratings, rooms & amenities
- [**Etsy Scraper**](https://www.omkar.cloud/tools/etsy-scraper) — Etsy products: prices, discounts, shops & variations

## ⭐ Love It? [Star It ⭐!](https://github.com/omkarcloud/asos-scraper)

Star the repo ⭐ and become my star hero!

It's just 1 click, but it means the world to me.

[![Star us on GitHub](https://raw.githubusercontent.com/omkarcloud/google-maps-scraper/master/screenshots/star-us.png)](https://github.com/omkarcloud/asos-scraper)

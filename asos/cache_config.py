"""Cache TTL per /asos/* surface (cache.py, keyed on the validated params)."""
from datetime import timedelta

# products/search and categories/products: prices and the "selling fast"
# flags move through the day, the ranking with every restock
LISTING_CACHE = timedelta(minutes=30)
# the product page behind products/details: price and stock per size
PRODUCT_CACHE = timedelta(minutes=30)
# products/bulk exists to read stock and price now
BULK_CACHE = timedelta(minutes=10)
# products/reviews pages: a product gains a review every few days at most
REVIEWS_CACHE = timedelta(hours=6)
# products/similar: the site's recommendations for an anonymous visitor
SIMILAR_CACHE = timedelta(hours=6)
# search/suggestions: the suggestion index follows the catalogue
SUGGESTIONS_CACHE = timedelta(hours=12)
# categories/list and brands/list: the menu changes with campaigns, days apart
MENU_CACHE = timedelta(hours=12)
# countries/list: a store's countries, currencies and languages change in months
COUNTRIES_CACHE = timedelta(hours=24)

"""The /asos/* endpoint functions (route_glue's route_table calls them with
the schema's loaded kwargs).

Caching (cache.cached_call) sits here, keyed on the validated params:

  asos.search / asos.category   one listing page with its filters
  asos.product                  a product (or group) page, parsed once
  asos.bulk                     stock, price and summary of a list of ids
  asos.reviews / asos.similar   one page of reviews; one recommendation list
  asos.menu / asos.brands / asos.countries / asos.suggestions

Every endpoint answers for one country (`country`, default
config.ASOS_DEFAULT_COUNTRY): refs.market() turns it into the store, the
language and the currency the site's calls need.
"""
from concurrent.futures import ThreadPoolExecutor

import config
from asos import cache_config as ttl
from asos import parsers, refs
from asos.fetch import (MAX_REVIEWS_PAGE, MAX_SEARCH_ROWS, SITE_PAGE_SIZE, AsosNotFound, AsosUpstreamError,
                        fetch_brands_page, fetch_category, fetch_countries, fetch_navigation, fetch_product_page,
                        fetch_reviews, fetch_search, fetch_similar, fetch_stock_price, fetch_suggestions,
                        fetch_summaries, listing_params)
from cache import cached_call
from scraper_utils import fanout

# The site reads a price range only as a pair (priceMin alone is ignored,
# 2026-12-10), so a lone min_price is sent with a ceiling no item reaches.
PRICE_CEILING = 1000000
_bulk_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="asos-bulk")     # products/bulk: its two calls side by side


# ---- listings ------------------------------------------------------------------------

def _facet_filters(data):
    """The request's filters as the site's [(facet id, 'id,id')]."""
    pairs = []
    if data.get("gender"):
        pairs.append(("floor", refs.GENDERS[data["gender"]]))
    if data.get("deal"):
        pairs.append(("range", refs.DEALS[data["deal"]]))
    if data.get("discount"):
        pairs.append(("discount_band", refs.DISCOUNTS[data["discount"]]))
    if data.get("new_in"):
        pairs.append(("freshness_band", refs.NEW_IN[data["new_in"]]))
    if data.get("color"):
        pairs.append(("base_colour", data["color"]))
    for name, facet in refs.ID_FACETS.items():
        if data.get(name):
            pairs.append((facet, data[name]))
    pairs += [tuple(pair) for pair in data.get("filters") or []]
    return pairs


def _listing_call(market, data):
    """The site's query for one listing page of a request."""
    low, high = data.get("min_price"), data.get("max_price")
    if low is not None and high is None:
        high = PRICE_CEILING
    offset = (data["page"] - 1) * SITE_PAGE_SIZE
    return listing_params(market, offset, SITE_PAGE_SIZE, refs.SORTS[data["sort"]], _facet_filters(data),
                          _whole(low), _whole(high))


def _whole(price):
    """10.0 -> 10 (the site writes whole prices without a decimal part)."""
    if price is None:
        return None
    return int(price) if float(price).is_integer() else price


def _products_search(**data):
    market = refs.market(data["country"])
    payload = fetch_search(market, data["query"], _listing_call(market, data))
    listing = parsers.parse_listing(payload, market, data["page"], SITE_PAGE_SIZE, reachable=MAX_SEARCH_ROWS,
                                    context_prices=bool(config.ASOS_CONTEXT_PRICES))
    listing.pop("category_name", None)
    return {"query": data["query"], "country": market["country"], "currency": market["currency"],
            "sort": data["sort"], **listing}


def products_search(**data):
    return cached_call("asos.search", data, _products_search, ttl.LISTING_CACHE)


def _category_products(**data):
    market = refs.market(data["country"])
    payload = fetch_category(market, data["category"], _listing_call(market, data))
    listing = parsers.parse_listing(payload, market, data["page"], SITE_PAGE_SIZE,
                                    context_prices=bool(config.ASOS_CONTEXT_PRICES))
    name = listing.pop("category_name", None)
    if not name:
        # the site answers a category it does not have with no rows and no name
        raise AsosNotFound(f"category {data['category']} not found")
    for key in ("is_partial_match", "is_spell_corrected", "alternate_search_terms"):
        listing.pop(key, None)
    category = {"id": int(data["category"]), "name": name, "link": refs.category_link(market, data["category"])}
    return {"category": category, "country": market["country"], "currency": market["currency"],
            "sort": data["sort"], **listing}


def categories_products(**data):
    return cached_call("asos.category", data, _category_products, ttl.LISTING_CACHE)


def _search_suggestions(**data):
    market = refs.market(data["country"])
    items = parsers.parse_suggestions(fetch_suggestions(market, data["query"]))
    return {"query": data["query"], "country": market["country"], "count": len(items), "items": items}


def search_suggestions(**data):
    return cached_call("asos.suggestions", data, _search_suggestions, ttl.SUGGESTIONS_CACHE)


# ---- one product ---------------------------------------------------------------------

def _read_page(market, number, group):
    html, link = fetch_product_page(market, number, group=group)
    data = parsers.page_data(html)
    if not data["product"]:
        raise AsosUpstreamError(f"the page of {number} carries no product")
    store, currency = parsers.page_store(data)
    if store and (store != market["store"] or (currency and currency != market["currency"])):
        raise AsosUpstreamError(f"the page of {number} was served for {store} / {currency}, "
                                f"not {market['store']} / {market['currency']}")
    link = link.split("#")[0].split("?")[0] if link else None
    barcodes = bool(config.ASOS_SIZE_BARCODES)
    if parsers.is_group(data):
        return parsers.parse_group(data, market, link, barcodes)
    return parsers.parse_product(data, market, link, barcodes)


def _product(country, product):
    """A product or group, from its page. `product` is "prd:<id>",
    "grp:<id>" or "id:<id>" (a bare number: a product first, then a group)."""
    market = refs.market(country)
    kind, _, number = product.partition(":")
    try:
        if kind == "grp":
            record = _read_page(market, number, True)
        else:
            try:
                record = _read_page(market, number, False)
            except AsosNotFound:
                if kind != "id":
                    raise
                record = _read_page(market, number, True)
    except AsosNotFound:
        raise AsosNotFound(f"product {number} not found in the {market['country']} store")
    return {**record, "country": market["country"], "currency": market["currency"]}


def products_details(**data):
    return cached_call("asos.product", {"country": data["country"], "product": data["product"]}, _product,
                       ttl.PRODUCT_CACHE)


def _products_bulk(country, products):
    market = refs.market(country)
    summaries, stock = fanout.on_pool(_bulk_pool, [lambda: fetch_summaries(market, products),
                                                   lambda: fetch_stock_price(market, products)])
    items, missing = parsers.parse_bulk(summaries, stock, market, products, bool(config.ASOS_SIZE_BARCODES))
    if not items:
        raise AsosNotFound("none of these products were found in the " + market["country"] + " store")
    return {"country": market["country"], "currency": market["currency"], "count": len(items), "items": items,
            "not_found": missing}


def products_bulk(**data):
    return cached_call("asos.bulk", {"country": data["country"], "products": data["products"]}, _products_bulk,
                       ttl.BULK_CACHE)


def _products_reviews(**data):
    market = refs.market(data["country"])
    number, page = data["product"], data["page"]
    payload = fetch_reviews(market, number, (page - 1) * MAX_REVIEWS_PAGE, MAX_REVIEWS_PAGE,
                            refs.REVIEW_SORTS[data["sort"]], data.get("rating"))
    parsed = parsers.parse_reviews(payload, number, page, MAX_REVIEWS_PAGE, bool(config.ASOS_REVIEWER_NICKNAMES))
    if not parsed["pagination"]["total_count"] and not fetch_summaries(market, [number]):
        # The reviews call answers a product it does not know like one without
        # reviews, so an empty answer is checked against the catalogue (with a
        # `rating` filter too: no review with that many stars looks the same).
        raise AsosNotFound(f"product {number} not found")
    return {"product_id": int(number), "country": market["country"], "sort": data["sort"],
            "rating_filter": data.get("rating"), **parsed}


def products_reviews(**data):
    return cached_call("asos.reviews", data, _products_reviews, ttl.REVIEWS_CACHE)


def _products_similar(**data):
    market = refs.market(data["country"])
    number = data["product"]
    kind, scope = refs.SIMILAR_TYPES[data["type"]]
    payload = fetch_similar(market, number, kind, scope)
    items = [parsers.parse_similar_row(raw, market) for raw in payload["recommendations"] if isinstance(raw, dict)]
    if not items and not fetch_summaries(market, [number]):
        # no recommendations: for a product the site does not know, say so
        raise AsosNotFound(f"product {number} not found")
    return {"product_id": int(number), "type": data["type"], "country": market["country"],
            "currency": market["currency"], "count": len(items), "items": items}


def products_similar(**data):
    return cached_call("asos.similar", data, _products_similar, ttl.SIMILAR_CACHE)


# ---- the menu, the brands, the countries ---------------------------------------------

def _categories_list(country):
    market = refs.market(country)
    items = parsers.parse_menu(fetch_navigation(market))
    return {"country": market["country"], "language": market["language"], "count": parsers.count_categories(items),
            "items": items}


def categories_list(**data):
    return cached_call("asos.menu", {"country": data["country"]}, _categories_list, ttl.MENU_CACHE)


def _brands_list(gender, country):
    market = refs.market(country)
    html, _ = fetch_brands_page(market, refs.BRAND_GENDERS[gender])
    parsed = parsers.parse_brands(html)
    if parsed is None:
        raise AsosUpstreamError("the brands page carries no brand list")
    title, items = parsed
    return {"gender": gender, "country": market["country"], "title": title, "count": len(items), "items": items}


def brands_list(**data):
    return cached_call("asos.brands", {"gender": data["gender"], "country": data["country"]}, _brands_list,
                       ttl.MENU_CACHE)


def _countries_list():
    items = parsers.parse_countries(fetch_countries())
    return {"count": len(items), "items": items}


def countries_list(**data):
    return cached_call("asos.countries", {}, _countries_list, ttl.COUNTRIES_CACHE)

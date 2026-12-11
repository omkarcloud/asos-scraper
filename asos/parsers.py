"""Raw asos.com answers -> clean dicts for every /asos/* endpoint. Pure
functions, no I/O.

Fixtures (asos/fixtures/, captured 2026-12-10 through asos/fetch.py on a
US residential exit; `.gz` = packed, the raw answer inside):

  search_dress.json, search_dress_filtered.json, search_groups.json,
  search_no_result.json, search_past_end.json, search_ignored_filter.json,
  search_kleid_de.json, category_shoes.json, category_not_found.json
                                   the listing API
  suggestions_dre.json, suggestions_none.json
  product_209863452.html.gz        a product page (sizes, rating, looks)
  product_beauty_21586202.html.gz  a product without sizes (barcode, saved count)
  product_partner_seller_202915566_gb.html.gz
                                   UK store: some sizes sold by a partner
  group_210940467.html.gz          a group of products sold together
  brands_men_us.html.gz            the A to Z brands page
  stockprice_five.json, summaries_five.json, stockprice_none.json,
  stockprice_partner_seller_gb.json, summaries_partner_seller_gb.json
                                   the catalogue API (the five ids: in stock,
                                   marked down, out of stock, no size, unknown)
  reviews_209863452.json, reviews_syndicated_21586202.json, reviews_none.json,
  reviews_unknown_product.json, reviews_past_end.json
  similar_209863452.json, similar_goes_with_209863452.json,
  similar_unknown_product.json
  navigation_us.json.gz, countries.json.gz

Units and forms of the site: a price is a decimal in the store's currency
(69.99) beside a display text that is dropped; a page's links are full,
a list's image, video and product links come without scheme or host; text
blocks are HTML; times are ISO 8601 in UTC.
"""
import re

from asos import refs
from scraper_utils.dates import iso_date, iso_day, iso_utc
from scraper_utils.pages import assigned_js_string_json, assigned_json_any
from scraper_utils.text import clean, html_to_text, multiline
from scraper_utils.values import amount, as_dict, as_list, bool_or_none, g, number, to_int

PAGE_VAR = "window.asos.pdp.config."
LISTING_VAR = "window.asos.plp._data"
ROW_KINDS = {"Product": "product", "MixMatchGroup": "group", "MixMatchProduct": "group_product"}
_LOOK_OCCASION_PREFIX = "pdp_ways_to_style_"

# a facet id -> the request param that takes its values
_FACET_PARAMS = {"brand": "brand", "size": "size", "attribute_1047": "product_type", "floor": "gender",
                 "range": "deal", "discount_band": "discount", "freshness_band": "new_in", "base_colour": "color"}
# the params whose public values are words: the site's value id -> the word
_VALUE_WORDS = {
    "gender": {token: word for word, token in refs.GENDERS.items()},
    "deal": {token: word for word, token in refs.DEALS.items()},
    "discount": {token: word for word, token in refs.DISCOUNTS.items()},
    "new_in": {token: word for word, token in refs.NEW_IN.items()},
    "color": {token: word for word, token in refs.COLORS.items()},
}


# ---- small pieces --------------------------------------------------------------------

def absolute(link):
    """'images.asos-media.com/a' / '//x/a' / 'https://x/a' -> an https link; None for none."""
    if not isinstance(link, str) or not link.strip():
        return None
    link = link.strip()
    if link.startswith("http://") or link.startswith("https://"):
        return link
    return "https://" + link.lstrip("/")


def _links(values):
    return [link for link in (absolute(v) for v in as_list(values)) if link]


def _value(price_part):
    """A price part is {"value": 69.99, "text": "$69.99"} (or null): its amount."""
    return amount(g(price_part, "value", default=None)) if isinstance(price_part, dict) else None


def parse_row_price(price, context_prices=False):
    """The price of a listing or recommendation row. `context_prices` adds
    `other_prices`: what the row costs in another setting the site names
    (its app's early-access sale), which the website's own listing does not
    print."""
    price = as_dict(price)
    out = {
        "current": _value(price.get("current")),
        "previous": _value(price.get("previous")),
        "rrp": _value(price.get("rrp")),
        "lowest_in_last_30_days": _value(price.get("lowestPriceInLast30Days")),
        "currency": clean(price.get("currency")),
        "is_marked_down": bool_or_none(price.get("isMarkedDown")),
        "is_outlet": bool_or_none(price.get("isOutletPrice")),
    }
    if context_prices:
        out["other_prices"] = [{"context": clean(c.get("context")), "current": _value(c.get("current")),
                                "discount_percent": number(c.get("discountPercentage"))}
                               for c in as_list(price.get("additionalContexts")) if isinstance(c, dict)]
    return out


def parse_stock_price(price):
    """The price the stock call gives a product or one of its sizes. The
    site repeats the current price as the previous one of an item that is
    not marked down: that is answered as no previous price."""
    price = as_dict(price)
    current, previous = _value(price.get("current")), _value(price.get("previous"))
    marked_down = bool_or_none(price.get("isMarkedDown"))
    if not marked_down and previous == current:
        previous = None
    return {
        "current": current,
        "previous": previous,
        "rrp": _value(price.get("rrp")),
        "lowest_in_last_30_days": amount(price.get("lowestPriceInLast30DaysValue")),
        "currency": clean(price.get("currency")),
        "discount_percent": number(price.get("discountPercentage")) or None,
        "lowest_in_last_30_days_discount_percent": number(price.get("lowestPriceInLast30DaysPercentage")),
        "is_marked_down": marked_down,
        "is_outlet": bool_or_none(price.get("isOutletPrice")),
        "started_at": iso_utc(price.get("startDateTime")),
        "previous_ended_at": iso_utc(price.get("previousEndDate")),
    }


def _named(value):
    """{"id": "ADD", "description": "adidas"} -> {id, name}; None for none."""
    if not isinstance(value, dict):
        return None
    return {"id": value.get("id"), "name": clean(value.get("description") or value.get("name"))}


# ---- listing rows --------------------------------------------------------------------

def _other_colors(raw):
    """The ids of the same item in its other colours (the row's colour group)."""
    ids = []
    for group in as_list(raw.get("facetGroupings")):
        for product in as_list(g(group, "products", default=None)):
            number_ = g(product, "productId", default=None)
            if number_ and number_ != raw.get("id") and number_ not in ids:
                ids.append(number_)
    return ids


def parse_row(raw, market, context_prices=False):
    """One product of a search, category or recommendation list."""
    kind = ROW_KINDS.get(raw.get("productType"), clean(raw.get("productType")))
    group_id = raw.get("groupId")
    return {
        "id": raw.get("id"),
        "name": clean(raw.get("name")),
        "link": refs.product_link(market, raw.get("id"), raw.get("url"), group=kind == "group"),
        "type": kind,
        "group_id": group_id,
        "product_code": to_int(raw.get("productCode")),
        "brand": clean(raw.get("brandName")),
        "color": clean(raw.get("colour")),
        "colorway_id": raw.get("colourWayId"),
        "price": parse_row_price(raw.get("price"), context_prices),
        "image": absolute(raw.get("imageUrl")),
        "additional_images": _links(raw.get("additionalImageUrls")),
        "video": absolute(raw.get("videoUrl")),
        "other_color_product_ids": _other_colors(raw),
        "has_more_colors": bool_or_none(raw.get("hasVariantColours", raw.get("hasMultipleColoursInStock"))),
        "has_multiple_prices": bool_or_none(raw.get("hasMultiplePrices", raw.get("hasMultiplePricesInStock"))),
        "is_selling_fast": bool_or_none(raw.get("isSellingFast")),
        "is_restocking_soon": bool_or_none(raw.get("isRestockingSoon")),
        "is_promotion": bool_or_none(raw.get("isPromotion")),
        "is_new": bool_or_none(raw.get("isNew")),
        "is_sponsored": bool(raw.get("sponsoredCampaignId") or raw.get("advertisement")),
    }


def parse_similar_row(raw, market):
    """One recommended product: the listing row's keys, with the pictures
    the recommendation call adds."""
    row = parse_row(raw, market)
    row["flat_lay_images"] = _links([g(i, "url", default=None) for i in as_list(raw.get("flatlayImages"))])
    for key in ("color", "other_color_product_ids", "is_promotion", "is_new", "is_sponsored"):
        row.pop(key, None)        # the recommendation call does not carry them
    return row


def parse_filters(facets):
    """The listing's facets -> [{id, name, param, values: [{value, name,
    count, is_selected}]}]. `param` is the request param that takes a
    value; `value` is written the way that param reads it. The price facet
    is left out (parse_price_range reads it)."""
    out = []
    for facet in as_list(facets):
        facet_id = g(facet, "id", default=None)
        if not facet_id or facet_id == "currentprice":
            continue
        param = _FACET_PARAMS.get(facet_id, "filters")
        words = _VALUE_WORDS.get(param, {})
        values = []
        for item in as_list(facet.get("facetValues")):
            value_id = str(item.get("id"))
            value = words.get(value_id, value_id)
            values.append({
                "value": f"{facet_id}:{value_id}" if param == "filters" else value,
                "name": clean(item.get("name")),
                "count": to_int(item.get("count")),
                "is_selected": bool_or_none(item.get("isSelected")),
            })
        out.append({"id": facet_id, "name": clean(facet.get("name")), "param": param, "values": values})
    return out


def parse_price_range(facets):
    """The lowest and highest price in the listing (the site's price slider)."""
    for facet in as_list(facets):
        if g(facet, "id", default=None) == "currentprice":
            bounds = [number(g(v, "id", default=None)) for v in as_list(facet.get("facetValues"))]
            bounds = [b for b in bounds if b is not None]
            if bounds:
                return {"min": min(bounds), "max": max(bounds)}
    return None


def pagination(page, per_page, total, reachable=None):
    """The block route_glue.paginate lifts. `reachable` caps the pages at
    the rows the site serves (a search stops at 1,000) while `total_count`
    stays the site's own figure."""
    total = to_int(total) or 0
    rows = min(total, reachable) if reachable else total
    return {"page": page, "items_per_page": per_page, "total_pages": -(-rows // per_page), "total_count": total}


def parse_listing(payload, market, page, per_page, reachable=None, context_prices=False):
    """A search or category answer -> its rows, filters and pagination."""
    meta = as_dict(payload.get("searchPassMeta"))
    return {
        "category_name": clean(payload.get("categoryName")),
        "is_partial_match": bool_or_none(meta.get("isPartial")),
        "is_spell_corrected": bool_or_none(meta.get("isSpellcheck")),
        "alternate_search_terms": [clean(t) for t in as_list(meta.get("alternateSearchTerms")) if clean(t)],
        "price_range": parse_price_range(payload.get("facets")),
        "items": [parse_row(raw, market, context_prices) for raw in as_list(payload.get("products"))
                  if isinstance(raw, dict)],
        "filters": parse_filters(payload.get("facets")),
        "pagination": pagination(page, per_page, payload.get("itemCount"), reachable),
    }


def parse_suggestions(payload):
    items = []
    for group in as_list(payload.get("suggestionGroups")):
        for raw in as_list(g(group, "suggestions", default=None)):
            term = clean(g(raw, "searchTerm", default=None))
            if term:
                items.append({"term": term, "results_count": to_int(raw.get("numberOfResults"))})
    return items


# ---- sizes ---------------------------------------------------------------------------

def parse_size(variant, stock=None, barcodes=True):
    """One size of a product: the page's (or the summary's) record of it,
    joined with the stock call's record of the same variant id."""
    stock = as_dict(stock)
    has_stock = bool(stock)
    return {
        "variant_id": variant.get("variantId", variant.get("id")),
        "size": clean(variant.get("size") or variant.get("displaySizeText") or variant.get("brandSize")),
        "brand_size": clean(variant.get("brandSize")),
        "size_id": variant.get("sizeId"),
        "size_order": to_int(variant.get("sizeOrder")),
        "color": clean(variant.get("colour")),
        "colorway_id": variant.get("colourWayId"),
        "sku": clean(variant.get("sku")) if barcodes else None,
        "ean": clean(variant.get("ean")) if barcodes else None,
        "country_of_manufacture": clean(variant.get("countryOfManufacture")),
        "is_primary": bool_or_none(variant.get("isPrimary")),
        "is_available": bool_or_none(variant.get("isAvailable")),
        "is_in_stock": bool_or_none(stock.get("isInStock")),
        "is_low_in_stock": bool_or_none(stock.get("isLowInStock")),
        "is_restocking_soon": bool_or_none(stock.get("isRestockingSoon")),
        "has_ingredients": bool_or_none(variant.get("hasIngredients")),
        "price": parse_stock_price(stock.get("price")) if has_stock else None,
        "seller": _named(stock.get("seller")),
        "shipped_from": _named(stock.get("source")),
    }


def _sizes(variants, stock_row, barcodes):
    by_id = {v.get("id"): v for v in as_list(g(stock_row, "variants", default=None)) if isinstance(v, dict)}
    rows = [parse_size(v, by_id.get(v.get("variantId", v.get("id"))), barcodes)
            for v in as_list(variants) if isinstance(v, dict)]
    return sorted(rows, key=lambda row: (row["size_order"] is None, row["size_order"] or 0))


def _stock_fields(stock_row):
    """What the stock call says of a product as a whole."""
    stock_row = as_dict(stock_row)
    return {
        "price": parse_stock_price(stock_row.get("productPrice")) if stock_row else None,
        "is_in_stock": bool_or_none(stock_row.get("isInStock")),
        "is_restocking_soon": bool_or_none(stock_row.get("isRestockingSoon")),
        "restocking_lead_time": stock_row.get("restockingLeadTime"),
        "has_multiple_prices_in_stock": bool_or_none(stock_row.get("hasMultiplePricesInStock")),
        "has_multiple_colors_in_stock": bool_or_none(stock_row.get("hasMultipleColoursInStock")),
    }


# ---- the product page ----------------------------------------------------------------

def page_data(html):
    """What a product page's scripts assign: {product, stock, ratings,
    description, looks, breadcrumbs, related_categories, stock_link}. `product`
    is None for a page that is not a product's."""
    product = assigned_json_any(html, PAGE_VAR + "product")
    link = re.search(re.escape(PAGE_VAR) + r"stockPriceApiUrl\s*=\s*'([^']*)'", html or "")
    return {
        "product": product if isinstance(product, dict) and product.get("id") else None,
        "stock": as_list(assigned_js_string_json(html, PAGE_VAR + "stockPriceResponse")),
        "ratings": as_dict(assigned_json_any(html, PAGE_VAR + "ratings")),
        "description": as_dict(assigned_json_any(html, PAGE_VAR + "productDescription")),
        "looks": as_list(assigned_json_any(html, PAGE_VAR + "looks")),
        "breadcrumbs": as_list(assigned_json_any(html, PAGE_VAR + "breadcrumbsData")),
        "related_categories": as_list(assigned_json_any(html, PAGE_VAR + "relatedCategories")),
        "stock_link": link.group(1) if link else None,
    }


def page_store(data):
    """The (store, currency) a product page was served for, read from its
    own stock call link; (None, None) when the page names none."""
    query = (data.get("stock_link") or "").partition("?")[2]
    params = dict(pair.split("=", 1) for pair in query.split("&") if "=" in pair)
    return params.get("store"), params.get("currency")


def _images(images):
    return [{"link": absolute(i.get("url")), "color": clean(i.get("colour")), "is_primary": bool_or_none(i.get("isPrimary"))}
            for i in as_list(images) if isinstance(i, dict) and i.get("url") and i.get("isVisible", True)]


def _payment_promotions(raw):
    """{provider: {country: {currency: {minimumTransactionAmount, ...}}}} -> rows."""
    rows = []
    for provider, countries in as_dict(raw).items():
        for country, currencies in as_dict(countries).items():
            for currency, limits in as_dict(currencies).items():
                rows.append({"provider": provider, "country": str(country).upper(), "currency": str(currency).upper(),
                             "minimum_amount": amount(g(limits, "minimumTransactionAmount", default=None)),
                             "maximum_amount": amount(g(limits, "maximumTransactionAmount", default=None))})
    return rows


def _saved_count(raw):
    raw = as_dict(raw)
    if not raw.get("canShowSaveCount"):
        return None, None
    # lastChanged is written month first with a clock time: "12/10/2026 06:00:00"
    return to_int(raw.get("value")), iso_date(str(raw.get("lastChanged") or "").split(" ")[0])


def _shipping(raw):
    raw = as_dict(raw)
    return {"has_restrictions": bool_or_none(raw.get("shippingRestrictionsVisible")),
            "countries": [c for c in as_list(raw.get("shippingRestrictionsIncludedCountries")) if isinstance(c, str)]}


def parse_page_review(raw):
    """One of the reviews a product page carries beside its rating."""
    badges = as_dict(raw.get("badges"))
    return {
        "id": clean(raw.get("id")),
        "rating": to_int(raw.get("rating")),
        "title": clean(raw.get("title")),
        "text": multiline(raw.get("reviewText")),
        "submitted_ago": clean(raw.get("submissionRecency")),
        "experienced_on": iso_day(raw.get("dateOfUserExperience")),
        "locale": clean(raw.get("contentLocale")),
        "is_verified_purchaser": "verifiedPurchaser" in badges,
        "is_incentivized": "incentivizedReview" in badges,
        "syndication_source": _syndication(raw.get("syndicationSource")),
        "photos": _photos(raw.get("photos")),
    }


def parse_page_rating(ratings):
    """The rating block of a product page; None for a product without reviews."""
    if not ratings or not ratings.get("totalReviewCount"):
        return None
    return {
        "average": number(ratings.get("averageOverallRating")),
        "star_rating": number(ratings.get("averageOverallStarRating")),
        "count": to_int(ratings.get("totalReviewCount")),
        "distribution": _distribution(ratings.get("ratingDistribution")),
        "sub_ratings": [{"name": clean(s.get("label")), "percent": number(s.get("percentage")),
                         "min_label": clean(s.get("minLabel")), "max_label": clean(s.get("maxLabel"))}
                        for s in as_list(ratings.get("subRatings")) if isinstance(s, dict)],
        "summary": clean(g(ratings, "reviewsSummary", "summary", default=None)),
        "summary_disclaimer": clean(g(ratings, "reviewsSummary", "disclaimer", default=None)),
    }


def _other_color_products(facet_group, market):
    rows = []
    for facet in as_list(g(facet_group, "facets", default=None)):
        for raw in as_list(g(facet, "products", default=None)):
            if not isinstance(raw, dict):
                continue
            rows.append({"id": raw.get("productId"), "name": clean(raw.get("name")),
                         "link": refs.product_link(market, raw.get("productId")),
                         "color": clean(raw.get("description")), "image": absolute(raw.get("imageUrl")),
                         "is_selected": bool_or_none(raw.get("isSelected")),
                         "is_in_stock": bool_or_none(raw.get("isInStock"))})
    return rows


def _looks(looks, stock):
    """The looks the site styles a product in. The page's own stock list
    covers the products of its looks, so each one carries its price."""
    stock = {g(row, "productId", default=None): row for row in stock if isinstance(row, dict)}
    out = []
    for look in looks:
        if not isinstance(look, dict):
            continue
        label = clean(look.get("endUseLabel")) or ""
        products = []
        for raw in as_list(look.get("products")):
            if not isinstance(raw, dict):
                continue
            picture = raw.get("lookProductImage") or g(raw, "images", 0, "url", default=None)
            products.append({"id": raw.get("id"), "name": clean(raw.get("name")), "link": absolute(raw.get("pdpUrl")),
                             "brand": clean(raw.get("brandName")), "product_code": to_int(raw.get("productCode")),
                             "image": absolute(picture), "colors_count": to_int(raw.get("totalNumberOfColours")),
                             "price": (parse_stock_price(g(stock.get(raw.get("id")), "productPrice", default=None))
                                       if raw.get("id") in stock else None),
                             "is_in_stock": bool_or_none(g(stock.get(raw.get("id")), "isInStock", default=None)),
                             "is_hero": bool_or_none(raw.get("isHero"))})
        out.append({"id": look.get("id"), "type": clean(look.get("type")),
                    "occasion": label[len(_LOOK_OCCASION_PREFIX):] if label.startswith(_LOOK_OCCASION_PREFIX) else (label or None),
                    "products": products})
    return out


def _breadcrumbs(rows):
    return [{"name": clean(r.get("Label")), "link": absolute(r.get("Url")),
             "category_id": r.get("id") if isinstance(r.get("id"), int) and r.get("id") > 0 else None}
            for r in rows if isinstance(r, dict) and clean(r.get("Label"))]


def _text(html):
    return html_to_text(html) if isinstance(html, str) and html.strip() else None


def parse_product(data, market, link, barcodes=True):
    """A product page's data (page_data) -> the product."""
    raw = data["product"]
    stock_row = next((row for row in data["stock"] if g(row, "productId", default=None) == raw.get("id")), None)
    description = data["description"]
    sizes = _sizes(raw.get("variants"), stock_row, barcodes)
    saved_count, saved_count_on = _saved_count(raw.get("saveCount"))
    primary = next((s for s in sizes if s["is_primary"]), sizes[0] if sizes else {})
    return {
        "id": raw.get("id"),
        "name": clean(raw.get("name")),
        "link": link or refs.product_link(market, raw.get("id")),
        "type": "product",
        "product_code": to_int(raw.get("productCode")),
        "brand": {"id": raw.get("brandId"), "name": clean(raw.get("brandName")),
                  "description": _text(description.get("brandDescription"))},
        "gender": clean(raw.get("gender")),
        "product_type": _named(raw.get("productType")),
        "color": primary.get("color"),
        "colors_count": to_int(raw.get("totalNumberOfColours")),
        "description": _text(description.get("productDescription") or raw.get("description")),
        "about": _text(description.get("aboutMe")),
        "size_and_fit": _text(description.get("sizeAndFit")),
        "care_info": _text(description.get("careInfo")),
        "fit_type": clean(g(raw, "fitType", "name", default=None)),
        "country_of_manufacture": clean(raw.get("countryOfManufacture")),
        **_stock_fields(stock_row),
        "is_selling_fast": bool_or_none(raw.get("sellingFast")),
        "is_discontinued": bool_or_none(raw.get("isDiscontinued")),
        "is_no_size": bool_or_none(raw.get("isNoSize")),
        "is_one_size": bool_or_none(raw.get("isOneSize")),
        "has_ingredients": bool_or_none(raw.get("hasVariantsWithIngredients")),
        "has_prop65_risk": bool_or_none(raw.get("hasVariantsWithProp65Risk")),
        "saved_count": saved_count,
        "saved_count_on": saved_count_on,
        "rating": parse_page_rating(data["ratings"]),
        "top_reviews": [parse_page_review(r) for r in as_list(data["ratings"].get("reviews")) if isinstance(r, dict)],
        "sizes": sizes,
        "images": _images(raw.get("images")),
        "video": absolute(g(raw, "media", "catwalkUrl", default=None)),
        "size_guide": absolute(raw.get("sizeGuide")) if raw.get("sizeGuideVisible") else None,
        "other_colors": _other_color_products(raw.get("facetGroup"), market),
        "looks": _looks(data["looks"], data["stock"]),
        "breadcrumbs": _breadcrumbs(data["breadcrumbs"]),
        "related_categories": [{"id": c.get("id"), "name": clean(c.get("friendlyName")), "link": absolute(c.get("linkUrl"))}
                               for c in data["related_categories"] if isinstance(c, dict)],
        "category_ids": [c.get("id") for c in as_list(raw.get("plpIds")) if isinstance(c, dict) and c.get("id")],
        "shipping_restrictions": _shipping(raw.get("shippingRestrictions")),
        "payment_promotions": _payment_promotions(raw.get("paymentPromotions")),
        "products": None,
    }


def parse_group(data, market, link, barcodes=True):
    """A group page's data -> the group with the products sold in it."""
    raw = data["product"]
    stock = {g(row, "productId", default=None): row for row in data["stock"] if isinstance(row, dict)}
    saved_count, saved_count_on = _saved_count(raw.get("saveCount"))
    products = []
    for member in as_list(raw.get("products")):
        if not isinstance(member, dict):
            continue
        stock_row = stock.get(member.get("id"))
        rating = as_dict(member.get("ratings"))
        products.append({
            "id": member.get("id"),
            "name": clean(member.get("name")),
            "link": absolute(member.get("url")),
            "product_code": to_int(member.get("productCode")),
            "brand": clean(member.get("brandName")),
            "image": absolute(g(member, "productImage", "url", default=None)),
            **_stock_fields(stock_row),
            "is_no_size": bool_or_none(member.get("isNoSize")),
            "rating": ({"average": number(rating.get("averageOverallRating")),
                        "star_rating": number(rating.get("averageOverallStarRating")),
                        "count": to_int(rating.get("totalReviewCount"))} if rating.get("totalReviewCount") else None),
            "sizes": _sizes(member.get("variants"), stock_row, barcodes),
            "size_guide": absolute(member.get("sizeGuide")) if member.get("sizeGuideVisible") else None,
            "shipping_restrictions": _shipping(member.get("shippingRestrictions")),
        })
    return {
        "id": raw.get("id"),
        "name": clean(raw.get("name")),
        "link": link or refs.product_link(market, raw.get("id"), group=True),
        "type": "group",
        "brand": {"id": None, "name": clean(raw.get("brandName")), "description": None},
        "has_prop65_risk": bool_or_none(raw.get("hasVariantsWithProp65Risk")),
        "saved_count": saved_count,
        "saved_count_on": saved_count_on,
        "images": _images(raw.get("images")),
        "breadcrumbs": _breadcrumbs(data["breadcrumbs"]),
        "payment_promotions": _payment_promotions(raw.get("paymentPromotions")),
        "products": products,
    }


def is_group(data):
    """True when a page's data is a group's (it lists its products)."""
    return isinstance(g(data, "product", "products", default=None), list)


# ---- products/bulk -------------------------------------------------------------------

def parse_bulk(summaries, stock_rows, market, asked, barcodes=True):
    """The summary and the stock row of each product, joined by id ->
    (the products the site knows, in the order asked; the ids it does not)."""
    summary = {str(g(row, "id", default="")): row for row in as_list(summaries) if isinstance(row, dict)}
    stock = {str(g(row, "productId", default="")): row for row in as_list(stock_rows) if isinstance(row, dict)}
    items, missing = [], []
    for number_ in asked:
        raw, stock_row = summary.get(str(number_)), stock.get(str(number_))
        if not raw and not stock_row:
            missing.append(int(number_) if str(number_).isdigit() else number_)
            continue
        raw = raw or {}
        product_id = raw.get("id") or g(stock_row, "productId", default=None)
        variants = raw.get("variants") or [{"id": v.get("id")} for v in as_list(g(stock_row, "variants", default=None))]
        items.append({
            "id": product_id,
            "name": clean(raw.get("name")),
            "link": absolute(raw.get("pdpUrl")) or refs.product_link(market, product_id),
            "product_code": to_int(raw.get("productCode")),
            "brand": {"id": raw.get("brandId"), "name": clean(raw.get("brandName"))},
            "color": clean(raw.get("colour")),
            **_stock_fields(stock_row),
            "is_available": bool_or_none(raw.get("isAvailable")),
            "is_no_size": bool_or_none(raw.get("isNoSize")),
            "is_one_size": bool_or_none(raw.get("isOneSize")),
            "is_hazmat": bool_or_none(raw.get("isHazmat")),
            "sizes": _sizes(variants, stock_row, barcodes),
            "images": [{"link": absolute(i.get("url")), "color": clean(i.get("colour")),
                        "is_primary": bool_or_none(i.get("isPrimary"))}
                       for i in as_list(raw.get("images")) if isinstance(i, dict) and i.get("url")],
            "flat_lay_images": _links([g(i, "url", default=None) for i in as_list(raw.get("flatlayImages"))]),
            "size_guide": absolute(raw.get("sizeGuide")),
        })
    return items, missing


# ---- reviews -------------------------------------------------------------------------

def _distribution(rows):
    out = [{"rating": to_int(r.get("ratingsValue")), "count": to_int(r.get("count"))}
           for r in as_list(rows) if isinstance(r, dict)]
    return sorted(out, key=lambda r: -(r["rating"] or 0))


def _syndication(raw):
    if not isinstance(raw, dict) or not raw.get("name"):
        return None
    return {"name": clean(raw.get("name")), "logo": absolute(raw.get("logoImageUrl")),
            "link": absolute(raw.get("contentLink"))}


def _photos(rows):
    out = []
    for photo in as_list(rows):
        if not isinstance(photo, dict):
            continue
        sizes = as_dict(photo.get("sizes"))
        # a page's review carries flat links, the reviews call a map of sizes
        out.append({"id": clean(photo.get("id")), "caption": clean(photo.get("caption")),
                    "thumbnail": absolute(g(sizes, "thumbnail", "url", default=None) or photo.get("thumbnailUrl")),
                    "image": absolute(g(sizes, "normal", "url", default=None) or photo.get("fullSizeUrl")),
                    "large_image": absolute(g(sizes, "large", "url", default=None))})
    return out


def _sub_ratings(values, order):
    values = as_dict(values)
    keys = [k for k in as_list(order) if k in values] + [k for k in values if k not in as_list(order)]
    return [{"name": clean(values[k].get("label")), "value": number(values[k].get("value", values[k].get("averageRating"))),
             "value_label": clean(values[k].get("valueLabel")), "range": to_int(values[k].get("valueRange")),
             "min_label": clean(values[k].get("minLabel")), "max_label": clean(values[k].get("maxLabel"))}
            for k in keys if isinstance(values[k], dict)]


def parse_review(raw, nicknames=True):
    badges = as_dict(raw.get("badges"))
    return {
        "id": clean(raw.get("id")),
        "product_id": to_int(raw.get("productId")),
        "rating": to_int(raw.get("rating")),
        "rating_range": to_int(raw.get("ratingRange")),
        "title": clean(raw.get("title")),
        "text": multiline(raw.get("reviewText")),
        "nickname": clean(raw.get("userNickname")) if nicknames else None,
        "submitted_at": iso_utc(raw.get("submissionTime")),
        "submitted_ago": clean(raw.get("submissionRecency")),
        "experienced_on": iso_day(g(raw, "additionalFields", "DateOfUserExperience", "value", default=None)),
        "locale": clean(raw.get("contentLocale")),
        "color": clean(raw.get("color")),
        "is_recommended": bool_or_none(raw.get("isRecommended")),
        "is_ratings_only": bool_or_none(raw.get("isRatingsOnly")),
        "is_verified_purchaser": "verifiedPurchaser" in badges,
        "is_incentivized": "incentivizedReview" in badges,
        "is_syndicated": bool_or_none(raw.get("isSyndicated")),
        "syndication_source": _syndication(raw.get("syndicationSource")),
        "sub_ratings": _sub_ratings(raw.get("secondaryRatings"), raw.get("secondaryRatingsOrder")),
        "photos": _photos(raw.get("photos")),
        "videos": _links([g(v, "url", default=None) or g(v, "videoUrl", default=None) for v in as_list(raw.get("videos"))]),
    }


def parse_review_stats(payload, number_):
    """The product's review statistics; None for a product without reviews."""
    stats = g(payload, "includes", "products", str(number_), "filteredReviewStatistics", default=None)
    if not isinstance(stats, dict):
        products = as_dict(g(payload, "includes", "products", default=None))
        stats = g(next(iter(products.values()), None), "filteredReviewStatistics", default=None)
    if not isinstance(stats, dict) or not stats.get("totalReviewCount"):
        return None
    return {
        "average": number(stats.get("averageOverallRating")),
        "star_rating": number(stats.get("averageOverallStarRating")),
        "range": to_int(stats.get("overallRatingRange")),
        "count": to_int(stats.get("totalReviewCount")),
        "ratings_only_count": to_int(stats.get("ratingsOnlyReviewCount")),
        "recommended_count": to_int(stats.get("recommendedCount")),
        "not_recommended_count": to_int(stats.get("notRecommendedCount")),
        "recommended_percent": number(stats.get("percentageRecommended")),
        "distribution": _distribution(stats.get("ratingDistribution")),
        "sub_ratings": _sub_ratings(stats.get("secondaryRatingsAverages"), stats.get("secondaryRatingsAveragesOrder")),
        "incentivized_count": to_int(next((v.get("count") for v in as_list(g(
            stats, "contextDataDistribution", "IncentivizedReview", "values", default=None))
            if isinstance(v, dict) and str(v.get("value")).lower() == "true"), None)),
    }


def parse_reviews(payload, number_, page, per_page, nicknames=True):
    return {
        "rating": parse_review_stats(payload, number_),
        "summary": clean(g(payload, "reviewsSummary", "summary", default=None)),
        "summary_disclaimer": clean(g(payload, "reviewsSummary", "disclaimer", default=None)),
        "includes_other_colors": bool_or_none(payload.get("familyGroupReviewsIncluded")),
        "items": [parse_review(r, nicknames) for r in as_list(payload.get("results")) if isinstance(r, dict)],
        "pagination": pagination(page, per_page, payload.get("totalResults")),
    }


# ---- the menu, the brands, the countries ---------------------------------------------

def parse_menu_node(node):
    """One entry of the store's menu, with everything under it."""
    link = as_dict(node.get("link"))
    content = as_dict(node.get("content"))
    return {
        "name": clean(content.get("title")),
        "subtitle": clean(content.get("subTitle")),
        "category_id": to_int(link.get("categoryId")),
        "link": absolute(link.get("webUrl")),
        "image": absolute(content.get("webLargeImageUrl") or content.get("mobileImageUrl")),
        # where the site leaves the entry out: "webLarge" (its desktop menu), "apps", "webSmall"
        "excluded_channels": [c for c in as_list(node.get("channelExclusions")) if isinstance(c, str)],
        "children": [parse_menu_node(child) for child in as_list(node.get("children")) if isinstance(child, dict)],
    }


def parse_menu(payload):
    return [parse_menu_node(node) for node in as_list(payload) if isinstance(node, dict)]


def count_categories(nodes):
    """How many entries of a menu lead to a category."""
    return sum((1 if node["category_id"] else 0) + count_categories(node["children"]) for node in nodes)


def parse_brands(html):
    """The A to Z brands page -> (its title, the brands in the page's order).
    None for a page without the list."""
    state = assigned_js_string_json(html, LISTING_VAR)
    brands = g(state, "brands", default=None)
    if not isinstance(brands, dict) or not isinstance(brands.get("groups"), list):
        return None
    items = []
    for group in brands["groups"]:
        if not isinstance(group, list) or len(group) < 2:
            continue
        for raw in as_list(group[1]):
            name = clean(g(raw, "title", default=None))
            if not name:
                continue
            link = absolute(raw.get("linkUrl"))
            items.append({"name": name, "letter": clean(group[0]), "category_id": refs.category_id_of(link), "link": link})
    return clean(brands.get("title")), items


def parse_country(raw):
    store = clean(raw.get("store"))
    return {
        "code": clean(raw.get("country")),
        "name": clean(raw.get("name")),
        "is_sold_to": bool(store),
        "store": store,
        "site_link": absolute(raw.get("siteUrl")),
        "flag": absolute(raw.get("imageUrl")),
        "major_country": clean(raw.get("majorCountry")),
        "region": clean(raw.get("region")),
        "currencies": [{"code": clean(c.get("currency")), "symbol": clean(c.get("symbol")),
                        "is_primary": bool_or_none(c.get("isPrimary"))}
                       for c in as_list(raw.get("currencies")) if isinstance(c, dict)],
        "languages": [{"code": clean(lang.get("language")), "name": clean(lang.get("name")),
                       "is_primary": bool_or_none(lang.get("isPrimary"))}
                      for lang in as_list(raw.get("languages")) if isinstance(lang, dict)],
        "size_schemas": [{"code": clean(s.get("sizeSchema")), "is_primary": bool_or_none(s.get("isPrimary"))}
                         for s in as_list(raw.get("sizeSchemas")) if isinstance(s, dict)],
    }


def parse_countries(payload):
    rows = [parse_country(raw) for raw in as_list(payload) if isinstance(raw, dict) and raw.get("country")]
    return sorted(rows, key=lambda row: row["name"] or "")

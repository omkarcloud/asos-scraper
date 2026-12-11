"""Offline tests for the ASOS parsers and reference resolvers, against the
raw answers in asos/fixtures/ (captured 2026-12-10)."""
import gzip
import json
import os

import pytest

from asos import api, parsers, refs

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
US, GB, DE = refs.market("US"), refs.market("GB"), refs.market("DE")


def raw(name):
    path = os.path.join(FIXTURES, name)
    if name.endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            return handle.read()
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def load(name):
    return json.loads(raw(name))


def keys_are_clean(value, path=""):
    """Every key snake_case, no `url` key, no empty text anywhere."""
    if isinstance(value, dict):
        for key, item in value.items():
            assert key == key.lower() and " " not in key and key != "url", f"{path}.{key}"
            keys_are_clean(item, f"{path}.{key}")
    elif isinstance(value, list):
        for item in value:
            keys_are_clean(item, path + "[]")
    else:
        assert value != "", path


# ---- listings ------------------------------------------------------------------------

def test_search_rows_and_pagination():
    listing = parsers.parse_listing(load("search_dress.json"), US, 1, 72, reachable=1000)
    keys_are_clean(listing)
    assert len(listing["items"]) == 24
    row = listing["items"][0]
    assert isinstance(row["id"], int) and row["name"] and row["brand"]
    assert row["link"].startswith("https://www.asos.com/us/") and "/prd/" in row["link"] and "#" not in row["link"]
    assert row["type"] == "product" and row["group_id"] is None
    assert row["price"]["currency"] == "USD" and isinstance(row["price"]["current"], (int, float))
    assert row["image"].startswith("https://images.asos-media.com/")
    assert all(link.startswith("https://") for link in row["additional_images"])
    assert row["is_sponsored"] is False
    # 19,000 dresses, but a search serves 1,000 rows: 14 pages of 72
    assert listing["pagination"]["total_count"] > 10000
    assert listing["pagination"] == {"page": 1, "items_per_page": 72, "total_pages": 14,
                                     "total_count": listing["pagination"]["total_count"]}
    assert listing["price_range"]["min"] < listing["price_range"]["max"]
    assert listing["is_spell_corrected"] is False and listing["alternate_search_terms"] == []


def test_a_row_names_the_same_item_in_other_colors():
    rows = parsers.parse_listing(load("search_dress.json"), US, 1, 72)["items"]
    with_colors = [row for row in rows if row["other_color_product_ids"]]
    assert with_colors and all(row["id"] not in row["other_color_product_ids"] for row in with_colors)


def test_filters_say_which_param_takes_each_value():
    filters = {f["id"]: f for f in parsers.parse_filters(load("search_dress.json")["facets"])}
    assert "currentprice" not in filters
    assert filters["floor"]["param"] == "gender"
    assert {v["value"] for v in filters["floor"]["values"]} <= {"women", "men", "unisex"}
    assert filters["range"]["param"] == "deal" and {v["value"] for v in filters["range"]["values"]} == {"sale", "new_season"}
    assert filters["discount_band"]["values"][0]["value"] in refs.DISCOUNTS
    assert filters["freshness_band"]["values"][0]["value"] in refs.NEW_IN
    assert filters["brand"]["param"] == "brand" and filters["brand"]["values"][0]["value"].isdigit()
    assert filters["attribute_1047"]["param"] == "product_type"
    black = next(v for v in filters["base_colour"]["values"] if v["name"].lower() == "black")
    assert black["value"] == "black" and refs.resolve_color(black["value"]) == "4"
    length = filters["attribute_10140"]
    assert length["param"] == "filters" and length["values"][0]["value"].startswith("attribute_10140:")
    # every value a result lists is one its param accepts
    assert refs.resolve_filters(length["values"][0]["value"]) == [tuple(length["values"][0]["value"].split(":"))]
    assert all(isinstance(v["count"], int) and v["is_selected"] is False for f in filters.values() for v in f["values"])


def test_a_filtered_search_marks_the_selected_values_and_keeps_the_price_order():
    listing = parsers.parse_listing(load("search_dress_filtered.json"), US, 1, 72, reachable=1000)
    selected = {f["id"]: [v["value"] for v in f["values"] if v["is_selected"]] for f in listing["filters"]}
    assert selected["range"] == ["sale"] and selected["brand"] == ["53"] and selected["base_colour"] == ["black"]
    assert selected["attribute_10140"] == ["attribute_10140:3680"]
    prices = [row["price"]["current"] for row in listing["items"]]
    assert prices == sorted(prices) and all(row["price"]["is_marked_down"] for row in listing["items"])
    assert all(row["price"]["previous"] > row["price"]["current"] for row in listing["items"])
    assert all(row["brand"] == "ASOS DESIGN" for row in listing["items"])


def test_group_rows():
    rows = parsers.parse_listing(load("search_groups.json"), US, 1, 72)["items"]
    kinds = {row["type"] for row in rows}
    assert kinds == {"product", "group", "group_product"}
    group = next(row for row in rows if row["type"] == "group")
    assert "/grp/" in group["link"] and group["group_id"] == group["id"]
    member = next(row for row in rows if row["type"] == "group_product")
    assert "/grp/" in member["link"] and member["group_id"] != member["id"]


def test_the_app_only_price_of_a_row_is_off_unless_asked():
    payload = load("search_groups.json")
    assert all("other_prices" not in row["price"] for row in parsers.parse_listing(payload, US, 1, 72)["items"])
    rows = parsers.parse_listing(payload, US, 1, 72, context_prices=True)["items"]
    priced = [row["price"]["other_prices"] for row in rows if row["price"]["other_prices"]]
    assert priced and priced[0][0]["context"] == "APP_EARLY_ACCESS_PRE_SALE" and priced[0][0]["current"] > 0
    assert priced[0][0]["discount_percent"] == 10


def test_empty_listings():
    nothing = parsers.parse_listing(load("search_no_result.json"), US, 1, 72, reachable=1000)
    assert nothing["items"] == [] and nothing["filters"] == [] and nothing["price_range"] is None
    assert nothing["pagination"] == {"page": 1, "items_per_page": 72, "total_pages": 0, "total_count": 0}
    past = parsers.parse_listing(load("search_past_end.json"), US, 15, 72, reachable=1000)
    assert past["items"] == [] and past["pagination"]["total_pages"] == 14 and past["pagination"]["total_count"] > 1000
    ignored = parsers.parse_listing(load("search_ignored_filter.json"), US, 1, 72)
    assert ignored["items"] == [] and ignored["pagination"]["total_count"] == 0


def test_a_listing_of_another_store_keeps_its_language_and_currency():
    listing = parsers.parse_listing(load("search_kleid_de.json"), DE, 1, 72)
    row = listing["items"][0]
    assert row["price"]["currency"] == "EUR" and row["link"].startswith("https://www.asos.com/de/")
    assert any(f["name"] == "Geschlecht" for f in listing["filters"])


def test_category_listing_and_unknown_category():
    listing = parsers.parse_listing(load("category_shoes.json"), US, 2, 72)
    assert listing["category_name"] == "Shoes, Boots & Sneakers" and len(listing["items"]) == 24
    assert listing["pagination"]["total_pages"] == -(-listing["pagination"]["total_count"] // 72)
    unknown = parsers.parse_listing(load("category_not_found.json"), US, 1, 72)
    assert unknown["category_name"] is None and unknown["items"] == []


def test_suggestions():
    items = parsers.parse_suggestions(load("suggestions_dre.json"))
    assert len(items) == 10 and items[0] == {"term": "dresses", "results_count": items[0]["results_count"]}
    assert all(isinstance(item["results_count"], int) for item in items)
    assert parsers.parse_suggestions(load("suggestions_none.json")) == []


# ---- the product page ----------------------------------------------------------------

def test_product_page():
    data = parsers.page_data(raw("product_209863452.html.gz"))
    assert parsers.page_store(data) == ("US", "USD") and not parsers.is_group(data)
    product = parsers.parse_product(data, US, "https://www.asos.com/us/asos-design/x/prd/209863452")
    keys_are_clean(product)
    assert product["id"] == 209863452 and product["type"] == "product" and product["product_code"] == 153362578
    assert product["brand"]["name"] == "ASOS DESIGN" and product["brand"]["id"] == 53 and product["brand"]["description"]
    assert product["gender"] == "Women" and product["product_type"] == {"id": 8416, "name": "Dresses"}
    assert product["color"] == "Plum" and product["country_of_manufacture"] == "MA" and product["fit_type"] == "Regular"
    assert "<" not in product["description"] and product["description"].startswith("Dresses by ASOS DESIGN")
    assert "Polyester" in product["about"] and "Model" in product["size_and_fit"] and product["care_info"]
    assert product["price"]["current"] == 69.99 and product["price"]["currency"] == "USD"
    assert product["price"]["previous"] is None and product["price"]["is_marked_down"] is False
    assert product["price"]["started_at"].endswith("Z")
    assert product["is_in_stock"] is True and product["is_discontinued"] is False
    assert product["rating"]["count"] == 55 and product["rating"]["average"] == 4.2
    assert [d["rating"] for d in product["rating"]["distribution"]] == [5, 4, 3, 2, 1]
    assert {s["name"] for s in product["rating"]["sub_ratings"]} == {"Fit", "Quality"}
    assert product["rating"]["summary"] and len(product["top_reviews"]) == 10
    review = product["top_reviews"][0]
    assert review["rating"] == 5 and review["text"] and review["experienced_on"] == "2026-03-20"
    assert review["photos"][0]["image"].startswith("https://") and "nickname" not in review
    assert len(product["sizes"]) == 8
    size = product["sizes"][0]
    assert size["size"] == "US 0" and size["sku"] == "154056254" and size["is_in_stock"] is True
    assert size["price"]["current"] == 69.99 and size["seller"] is None and size["shipped_from"] is None
    assert [s["size_order"] for s in product["sizes"]] == sorted(s["size_order"] for s in product["sizes"])
    assert len(product["images"]) == 4 and product["images"][0]["is_primary"] is True
    assert product["video"].startswith("https://www.asos-video.com/") and product["size_guide"].startswith("https://")
    assert [c["color"] for c in product["other_colors"]] == ["Plum", "Chocolate"]
    assert product["other_colors"][1]["is_in_stock"] is False
    look = product["looks"][0]
    assert look["occasion"] == "evening" and look["products"][0]["is_hero"] is True and len(look["products"]) == 5
    assert all(p["price"]["currency"] == "USD" and p["is_in_stock"] is not None for p in look["products"])
    assert [b["name"] for b in product["breadcrumbs"]][:3] == ["Home", "Women", "Dresses"]
    assert product["breadcrumbs"][2]["category_id"] == 8799 and 8799 in product["category_ids"]
    assert product["related_categories"][0]["id"] and "US" in product["shipping_restrictions"]["countries"]
    assert {"provider": "afterpay", "country": "US", "currency": "USD", "minimum_amount": 30,
            "maximum_amount": 1000} in product["payment_promotions"]
    assert product["saved_count"] is None and product["products"] is None


def test_product_without_sizes_carries_its_barcode_and_saved_count():
    data = parsers.page_data(raw("product_beauty_21586202.html.gz"))
    product = parsers.parse_product(data, US, None)
    assert product["is_no_size"] is True and product["has_ingredients"] is True and product["gender"] == "Unisex"
    assert product["link"] == "https://www.asos.com/us/prd/21586202"
    assert len(product["sizes"]) == 1 and product["sizes"][0]["ean"] == "5020465201779"
    assert product["saved_count"] > 100 and product["saved_count_on"] == "2026-12-10"
    assert product["other_colors"] == [] and product["looks"] == [] and product["video"] is None
    assert product["size_guide"] is None
    assert any(r["syndication_source"] for r in product["top_reviews"])


def test_barcodes_can_be_switched_off():
    data = parsers.page_data(raw("product_beauty_21586202.html.gz"))
    size = parsers.parse_product(data, US, None, barcodes=False)["sizes"][0]
    assert size["sku"] is None and size["ean"] is None and size["variant_id"]


def test_partner_sold_sizes_of_the_uk_store():
    data = parsers.page_data(raw("product_partner_seller_202915566_gb.html.gz"))
    assert parsers.page_store(data) == ("COM", "GBP")
    product = parsers.parse_product(data, GB, None)
    sellers = {(s["seller"] or {}).get("name") for s in product["sizes"]}
    assert sellers == {None, "adidas"}                       # the seller is per size, not per product
    partner = next(s for s in product["sizes"] if s["seller"])
    assert partner["seller"] == {"id": "ADD", "name": "adidas"} and partner["shipped_from"]["name"] == "adidas"
    assert partner["price"]["currency"] == "GBP" and product["link"] == "https://www.asos.com/prd/202915566"


def test_group_page():
    data = parsers.page_data(raw("group_210940467.html.gz"))
    assert parsers.is_group(data)
    group = parsers.parse_group(data, US, None)
    keys_are_clean(group)
    assert group["type"] == "group" and group["name"] == "ASOS DESIGN ruched front mini tea dress"
    assert group["link"] == "https://www.asos.com/us/grp/210940467" and len(group["products"]) == 4
    member = group["products"][0]
    assert member["id"] == 209937138 and "/prd/209937138" in member["link"] and member["image"].startswith("https://")
    assert member["price"]["currency"] == "USD" and member["sizes"] and member["sizes"][0]["is_in_stock"] is not None
    assert member["rating"] == {"average": 4.1, "star_rating": 4, "count": 9}


def test_a_page_without_a_product_gives_none():
    data = parsers.page_data("<html><script>window.asos.pdp.config.product = {\n id: 5,\n};</script></html>")
    assert data["product"] is None and data["stock"] == [] and parsers.page_store(data) == (None, None)
    assert parsers.page_data(None)["product"] is None


# ---- products/bulk -------------------------------------------------------------------

def test_bulk_joins_summary_and_stock_and_names_the_unknown_ids():
    asked = ["209863452", "212035461", "210519486", "21586202", "999999999"]
    items, missing = parsers.parse_bulk(load("summaries_five.json"), load("stockprice_five.json"), US, asked)
    keys_are_clean(items)
    assert [item["id"] for item in items] == [209863452, 212035461, 210519486, 21586202] and missing == [999999999]
    plain, sale, sold_out, beauty = items
    assert plain["price"]["current"] == 69.99 and plain["price"]["previous"] is None and plain["is_in_stock"] is True
    assert sale["price"] ["current"] == 75 and sale["price"]["previous"] == 150 and sale["price"]["discount_percent"] == 50
    assert sale["price"]["is_marked_down"] is True
    assert sold_out["is_in_stock"] is False and all(s["is_in_stock"] is False for s in sold_out["sizes"])
    assert beauty["is_no_size"] is True and beauty["sizes"][0]["ean"] == "5020465201779"
    assert plain["link"].startswith("https://www.asos.com/us/") and plain["brand"] == {"id": 53, "name": "ASOS DESIGN"}
    assert plain["sizes"][0]["size"] and plain["sizes"][0]["price"]["current"] == 69.99
    assert plain["images"][0]["link"].startswith("https://images.asos-media.com/")


def test_bulk_with_no_known_id():
    assert parsers.parse_bulk([], load("stockprice_none.json"), US, ["999999999"]) == ([], [999999999])


def test_bulk_partner_seller():
    items, _ = parsers.parse_bulk(load("summaries_partner_seller_gb.json"), load("stockprice_partner_seller_gb.json"),
                                  GB, ["202915566"])
    assert any(s["seller"] == {"id": "ADD", "name": "adidas"} for s in items[0]["sizes"])
    assert all(s["sku"] for s in items[0]["sizes"])


# ---- reviews -------------------------------------------------------------------------

def test_reviews():
    payload = load("reviews_209863452.json")
    parsed = parsers.parse_reviews(payload, "209863452", 1, 100)
    keys_are_clean(parsed)
    assert parsed["pagination"] == {"page": 1, "items_per_page": 100, "total_pages": 1, "total_count": 55}
    stats = parsed["rating"]
    assert stats["count"] == 55 and stats["average"] == 4.2 and stats["recommended_percent"] == 74
    assert stats["ratings_only_count"] == 15 and [d["rating"] for d in stats["distribution"]] == [5, 4, 3, 2, 1]
    assert {s["name"] for s in stats["sub_ratings"]} == {"Fit", "Quality"}
    assert parsed["summary"] and parsed["includes_other_colors"] is True
    review = parsed["items"][0]
    assert review["id"] == "1215510482" and review["product_id"] == 209863452 and review["rating"] == 5
    assert review["title"] == "Amazing" and review["nickname"] == "Pri1"
    assert review["submitted_at"] == "2026-03-20T16:37:12Z" and review["experienced_on"] == "2026-03-20"
    assert review["locale"] == "en_GB" and review["is_recommended"] is True and review["is_syndicated"] is False
    assert review["sub_ratings"][0] == {"name": "Fit", "value": 3, "value_label": "True to Size", "range": 5,
                                        "min_label": "Runs Small", "max_label": "Runs Large"}
    assert review["photos"][0]["thumbnail"].startswith("https://") and review["photos"][0]["large_image"]
    assert "author_id" not in review and "authorId" not in json.dumps(parsed)


def test_nicknames_can_be_switched_off():
    parsed = parsers.parse_reviews(load("reviews_209863452.json"), "209863452", 1, 100, nicknames=False)
    assert all(review["nickname"] is None for review in parsed["items"])


def test_syndicated_reviews():
    parsed = parsers.parse_reviews(load("reviews_syndicated_21586202.json"), "21586202", 1, 100)
    review = parsed["items"][0]
    assert review["is_syndicated"] is True and review["is_incentivized"] is True
    assert review["syndication_source"]["name"] == "cetaphil.co.uk" and review["syndication_source"]["logo"]
    assert parsed["rating"]["incentivized_count"] == 4


def test_reviews_none_unknown_and_past_the_end():
    parsed = parsers.parse_reviews(load("reviews_none.json"), "212035461", 1, 100)
    assert parsed["items"] == [] and parsed["rating"] is None and parsed["pagination"]["total_count"] == 0
    # the site answers a product it does not know exactly like one without reviews
    assert load("reviews_unknown_product.json") == load("reviews_none.json")
    parsed = parsers.parse_reviews(load("reviews_past_end.json"), "209863452", 6, 100)
    # a page past the end keeps the total but carries no statistics
    assert parsed["items"] == [] and parsed["pagination"]["total_count"] == 55 and parsed["rating"] is None


def test_reviews_of_an_unknown_product_are_not_found_with_a_rating_filter_too(monkeypatch):
    known = []
    monkeypatch.setattr(api, "fetch_reviews", lambda *args: load("reviews_unknown_product.json"))
    monkeypatch.setattr(api, "fetch_summaries", lambda market, numbers: known)
    for rating in (None, 3):
        with pytest.raises(api.AsosNotFound):
            api._products_reviews(product="999999999", page=1, sort="newest", rating=rating, country="US")
    # a product the catalogue knows, without a review of that many stars: an empty page
    known.append({"id": 212035461})
    answer = api._products_reviews(product="212035461", page=1, sort="newest", rating=3, country="US")
    assert answer["items"] == [] and answer["rating_filter"] == 3 and answer["pagination"]["total_count"] == 0


# ---- recommendations -----------------------------------------------------------------

@pytest.mark.parametrize("name", ["similar_209863452.json", "similar_goes_with_209863452.json"])
def test_similar_rows(name):
    rows = [parsers.parse_similar_row(r, US) for r in load(name)["recommendations"]]
    keys_are_clean(rows)
    assert len(rows) == 6
    row = rows[0]
    assert row["id"] and row["name"] and row["brand"] and "/prd/" in row["link"] and row["type"] == "product"
    assert row["price"]["currency"] == "USD" and row["price"]["current"] > 0 and row["price"]["previous"] is None
    assert row["image"].startswith("https://") and "is_sponsored" not in row and "flat_lay_images" in row
    assert "color" not in row                       # the recommendation call names no colour


def test_similar_unknown_product_is_an_empty_list():
    assert load("similar_unknown_product.json") == {"recommendations": []}


# ---- the menu, the brands, the countries ---------------------------------------------

def test_menu():
    menu = parsers.parse_menu(load("navigation_us.json.gz"))
    keys_are_clean(menu)
    assert [node["name"] for node in menu] == ["Men", "Women"]
    assert parsers.count_categories(menu) > 500

    def walk(nodes):
        for node in nodes:
            yield node
            yield from walk(node["children"])
    shoes = next(node for node in walk(menu) if node["category_id"] == 4209)
    assert shoes["link"].startswith("https://www.asos.com/us/men/") and "cid=4209" in shoes["link"]


def test_brands_page():
    title, items = parsers.parse_brands(raw("brands_men_us.html.gz"))
    assert title == "A-Z Men's Brands" and len(items) > 100
    nike = next(item for item in items if item["name"] == "Nike")
    assert nike == {"name": "Nike", "letter": "n", "category_id": 4766,
                    "link": "https://www.asos.com/us/men/a-to-z-of-brands/nike/cat/?cid=4766"}
    assert all(item["category_id"] for item in items)
    assert parsers.parse_brands("<html></html>") is None


def test_countries():
    rows = parsers.parse_countries(load("countries.json.gz"))
    keys_are_clean(rows)
    assert len(rows) == 250 and sum(1 for row in rows if row["is_sold_to"]) == 237
    by_code = {row["code"]: row for row in rows}
    us = by_code["US"]
    assert us["store"] == "US" and us["site_link"] == "https://www.asos.com/us" and "is_default" not in us
    assert us["currencies"] == [{"code": "USD", "symbol": "$", "is_primary": True}]
    assert us["languages"][0]["code"] == "en-US" and {"code": "US", "is_primary": True} in us["size_schemas"]
    assert [c["code"] for c in by_code["AE"]["currencies"]] == ["AED", "GBP"]
    assert by_code["CU"]["is_sold_to"] is False and by_code["CU"]["store"] is None


def test_the_country_table_matches_the_sites_own_list():
    for row in parsers.parse_countries(load("countries.json.gz")):
        if not row["is_sold_to"]:
            assert row["code"] not in refs.COUNTRIES
            continue
        store, language, currency, _, others = refs.COUNTRIES[row["code"]]
        assert store == row["store"] and store in refs.STORE_PATHS
        assert language == next(lang["code"] for lang in row["languages"] if lang["is_primary"])
        assert currency == next(c["code"] for c in row["currencies"] if c["is_primary"])
        assert set(others) == {c["code"] for c in row["currencies"]} - {currency}


# ---- small pieces and refs -----------------------------------------------------------

def test_absolute_and_prices():
    assert parsers.absolute("images.asos-media.com/a") == "https://images.asos-media.com/a"
    assert parsers.absolute("//x.com/a") == "https://x.com/a" and parsers.absolute("https://x/a") == "https://x/a"
    assert parsers.absolute("") is None and parsers.absolute(None) is None
    assert parsers.parse_row_price(None)["current"] is None
    marked = parsers.parse_stock_price({"current": {"value": 75.0}, "previous": {"value": 150.0}, "isMarkedDown": True,
                                        "currency": "USD", "discountPercentage": 50})
    assert (marked["current"], marked["previous"], marked["discount_percent"]) == (75, 150, 50)
    assert parsers.parse_stock_price({})["current"] is None


def test_market():
    assert refs.market("us") == {"country": "US", "store": "US", "language": "en-US", "currency": "USD",
                                 "size_schema": "US", "path": "/us"}
    assert refs.market("AT")["store"] == "DE" and refs.market("AT")["path"] == "/de"
    assert refs.market("gb")["path"] == "" and refs.market("IN")["store"] == "ROW"
    assert refs.market(None)["country"] == "US"
    with pytest.raises(ValueError, match="does not sell to CU"):
        refs.market("CU")


def test_resolve_product():
    assert refs.resolve_product("209863452") == "id:209863452"
    link = "https://www.asos.com/us/asos-design/a-dress/prd/209863452#colourWayId-209863458"
    assert refs.resolve_product(link) == "prd:209863452"
    assert refs.resolve_product("www.asos.com/de/x/prd/209863452?clr=plum") == "prd:209863452"
    assert refs.resolve_product("https://www.asos.com/us/a/b/grp/210940467") == "grp:210940467"
    member = "https://www.asos.com/us/a/b/grp/212151813#colourWayId-211142906&productId-211142893"
    assert refs.resolve_product(member) == "prd:211142893"
    assert refs.resolve_product_id(link) == "209863452"
    for bad in ("abc", "12", "https://www.zara.com/us/x/prd/209863452", "https://www.asos.com/us/women/"):
        with pytest.raises(ValueError):
            refs.resolve_product(bad)
    with pytest.raises(ValueError, match="group"):
        refs.resolve_product_id("https://www.asos.com/us/a/b/grp/210940467")


def test_resolve_products_and_category():
    assert refs.resolve_products("209863452, https://www.asos.com/us/a/prd/21586202,209863452") == ["209863452", "21586202"]
    with pytest.raises(ValueError, match="At most 100"):
        refs.resolve_products(",".join(str(200000000 + i) for i in range(101)))
    with pytest.raises(ValueError, match="'abc'"):
        refs.resolve_products("209863452,abc")
    assert refs.resolve_category("4209") == "4209"
    assert refs.resolve_category("https://www.asos.com/us/men/shoes-boots-sneakers/cat/?cid=4209&refine=brand:18") == "4209"
    for bad in ("shoes", "https://www.asos.com/us/men/", "https://example.com/cat/?cid=4209"):
        with pytest.raises(ValueError):
            refs.resolve_category(bad)


def test_filter_resolvers():
    assert refs.resolve_colors("Black, grey, 25") == "4,16,25"
    with pytest.raises(ValueError):
        refs.resolve_colors("teal")
    assert refs.resolve_filters("attribute_10140:3680|attribute_10150:7060,60770") == [
        ("attribute_10140", "3680"), ("attribute_10150", "7060,60770")]
    for bad in ("attribute_10140", "brand:53", "foo:1", "attribute_1:1|attribute_1:2", "attribute_1:a b"):
        with pytest.raises(ValueError):
            refs.resolve_filters(bad)
    assert refs.resolve_ids("brand")("53, 13511,53") == "53,13511"
    with pytest.raises(ValueError):
        refs.resolve_ids("brand")("nike")


def test_the_listing_call_of_a_request():
    data = {"page": 3, "sort": "price_low_to_high", "min_price": 10.0, "max_price": None, "gender": "men",
            "deal": "sale", "discount": "60_or_more", "new_in": "last_7_days", "color": "4,16", "brand": "53",
            "size": None, "product_type": "8416", "filters": [("attribute_10140", "3680")]}
    params = api._listing_call(US, data)
    assert params["offset"] == 144 and params["limit"] == 72 and params["sort"] == "priceasc"
    assert (params["store"], params["lang"], params["currency"], params["country"]) == ("US", "en-US", "USD", "US")
    assert params["floor"] == "1001" and params["range"] == "sale" and params["discount_band"] == "6"
    assert params["freshness_band"] == "3" and params["base_colour"] == "4,16" and params["brand"] == "53"
    assert params["attribute_1047"] == "8416" and params["attribute_10140"] == "3680" and "size" not in params
    # the site reads a price range only as a pair
    assert params["priceMin"] == 10 and params["priceMax"] == api.PRICE_CEILING
    plain = api._listing_call(US, {"page": 1, "sort": "recommended"})
    assert "sort" not in plain and "priceMin" not in plain and "priceMax" not in plain

"""Reference resolvers, the store table and the filter tokens for /asos/*.

What identifies a record on asos.com (seen 2026-12-10):

  product    a number (209863452). Its page is
             https://www.asos.com/us/<brand>/<name>/prd/209863452, and
             /us/prd/209863452 redirects there.
  group      items sold together that can be bought separately ("mix and
             match"): a number of its own (210940467), its page is
             .../grp/210940467. Its members are products.
  category   a number (4209), the `cid` of a listing link
             (https://www.asos.com/us/men/shoes-boots-sneakers/cat/?cid=4209).
             A brand page is a category too (Nike for men: cid=4766).

The site is one catalogue served through 14 stores. A store has a path
(/us, /de, ... and none for the UK store and the two "rest of" stores),
and a country inside a store is picked by the `browseCountry` cookie on
pages and by the store / country / currency / lang params on JSON calls.
"""
import re
from urllib.parse import parse_qs, urlsplit

from asos.countries import COUNTRIES

SITE = "https://www.asos.com"
DEFAULT_COUNTRY = "US"

# the path each store's pages live under
STORE_PATHS = {"US": "/us", "COM": "", "ROW": "", "ROE": "", "DE": "/de", "FR": "/fr", "ES": "/es", "IT": "/it",
               "AU": "/au", "NL": "/nl", "SE": "/se", "DK": "/dk", "PL": "/pl", "RU": "/ru"}

MAX_BULK = 100              # stockprice and summaries refuse more than 100 ids (HTTP 400, measured 2026-12-10)

_ID_RE = re.compile(r"^\d{4,12}$")
_PRODUCT_LINK_RE = re.compile(r"/(prd|grp)/(\d{4,12})(?:[/?#]|$)")
_HOST_RE = re.compile(r"^(?:[a-z0-9-]+\.)*asos\.com$")
_PRODUCT_HELP = "Use a product id (209863452) or an asos.com product link (.../prd/209863452 or .../grp/210940467)."
_CATEGORY_HELP = ("Use a category id (4209) or an asos.com category link "
                  "(https://www.asos.com/us/men/shoes-boots-sneakers/cat/?cid=4209).")


# ---- stores --------------------------------------------------------------------------

def market(country):
    """What the site needs to answer for a country: {country, store,
    language, currency, size_schema, path}. ValueError (a 400) for a country
    the site does not sell to."""
    code = (country or DEFAULT_COUNTRY).upper()
    row = COUNTRIES.get(code)
    if not row:
        raise ValueError(f"ASOS does not sell to {code}. /asos/countries/list has every country it does.")
    store, language, currency, size_schema, _ = row
    return {"country": code, "store": store, "language": language, "currency": currency,
            "size_schema": size_schema, "path": STORE_PATHS.get(store, "")}


def store_link(market_, path=""):
    """A link inside a country's store: store_link(m, "/prd/1") -> https://www.asos.com/us/prd/1."""
    return f"{SITE}{market_['path']}{path}"


# ---- products ------------------------------------------------------------------------

def _asos_link(value):
    """The parsed link when `value` is an asos.com link, else None. A link
    of another site is a ValueError."""
    text = value.strip()
    if "://" not in text and not text.lower().startswith(("www.", "asos.com", "m.asos.com")):
        return None
    parts = urlsplit(text if "://" in text else "https://" + text)
    if not _HOST_RE.match((parts.hostname or "").lower()):
        raise ValueError("not an asos.com link")
    return parts


def resolve_product(value):
    """A product id or an asos.com product / group link -> "prd:<id>",
    "grp:<id>", or "id:<id>" for a bare number (a product first, then a
    group, decided by the site)."""
    text = (value or "").strip()
    if _ID_RE.match(text):
        return "id:" + text
    try:
        parts = _asos_link(text)
    except ValueError:
        raise ValueError("That link is not an asos.com link. " + _PRODUCT_HELP)
    if parts is not None:
        match = _PRODUCT_LINK_RE.search(parts.path)
        if match:
            # a row of a group links to the group with the member in its fragment (#...&productId-211142893)
            member = re.search(r"productId-(\d{4,12})", parts.fragment or "")
            if match.group(1) == "grp" and member:
                return "prd:" + member.group(1)
            return f"{match.group(1)}:{match.group(2)}"
    raise ValueError("Not a product id or product link. " + _PRODUCT_HELP)


def resolve_product_id(value):
    """A product id or product link -> the id as text (for the endpoints
    that take a product only, not a group)."""
    kind, _, number = resolve_product(value).partition(":")
    if kind == "grp":
        raise ValueError("That is a group of products. Use the id of one of its products "
                         "(/asos/products/details lists them).")
    return number


def resolve_products(value):
    """'209863452, <link>, ...' -> the product ids in order, repeats dropped (at most 100).
    A list pasted one per line is read too: the schema's field hands a line
    break over as a space, so any whitespace separates like a comma."""
    ids = []
    for raw in re.split(r"[,\s]+", value or ""):
        if not raw.strip():
            continue
        try:
            number = resolve_product_id(raw)
        except ValueError as e:
            raise ValueError(f"{raw.strip()[:60]!r}: {e}")
        if number not in ids:
            ids.append(number)
    if not ids:
        raise ValueError("Give at least one product id or product link, comma-separated.")
    if len(ids) > MAX_BULK:
        raise ValueError(f"At most {MAX_BULK} products per call (got {len(ids)}).")
    return ids


def resolve_category(value):
    """A category id or an asos.com listing link (its `cid`) -> the id as text."""
    text = (value or "").strip()
    if _ID_RE.match(text) or re.match(r"^\d{1,12}$", text):
        return text
    try:
        parts = _asos_link(text)
    except ValueError:
        raise ValueError("That link is not an asos.com link. " + _CATEGORY_HELP)
    if parts is not None:
        cid = (parse_qs(parts.query).get("cid") or [""])[0]
        if re.match(r"^\d{1,12}$", cid):
            return cid
    raise ValueError("Not a category id or category link. " + _CATEGORY_HELP)


def product_link(market_, number, slug=None, group=False):
    """The page of a product (or group) in a country's store. `slug` is the
    site's own relative link ("brand/name/prd/1#colourWayId-2"), when a row
    carries one."""
    if slug:
        if slug.startswith("http"):
            return slug.split("#")[0]
        return store_link(market_, "/" + slug.lstrip("/").split("#")[0])
    return store_link(market_, f"/{'grp' if group else 'prd'}/{number}")


def category_link(market_, category_id):
    return store_link(market_, f"/cat/?cid={category_id}")


def category_id_of(link):
    """The `cid` of a listing link, as an int; None when it has none."""
    if not isinstance(link, str):
        return None
    cid = (parse_qs(urlsplit(link).query).get("cid") or [""])[0]
    return int(cid) if cid.isdigit() else None


# ---- filters and sorts (public value -> the site's token) ----------------------------
# Each token was seen changing the answer on 2026-12-10 (job folder, samples/search_*).

SORTS = {"recommended": None, "newest": "freshness", "price_low_to_high": "priceasc", "price_high_to_low": "pricedesc"}
GENDERS = {"women": "1000", "men": "1001", "unisex": "2001"}                      # facet `floor`
DEALS = {"sale": "sale", "new_season": "new_season"}                              # facet `range`
DISCOUNTS = {"up_to_20": "1", "20_to_30": "2", "30_to_40": "3", "40_to_50": "4",  # facet `discount_band`
             "50_to_60": "5", "60_or_more": "6"}
NEW_IN = {"today": "1", "yesterday": "2", "last_7_days": "3", "last_14_days": "4", "last_28_days": "5"}   # `freshness_band`
COLORS = {"red": "1", "green": "2", "blue": "3", "black": "4", "white": "5", "yellow": "6", "orange": "7",   # `base_colour`
          "purple": "8", "pink": "9", "brown": "10", "gold": "11", "silver": "12", "copper": "14", "gray": "16",
          "multi": "17", "no_color": "21", "navy": "33", "auburn": "34", "blonde": "35", "neutral": "37"}
COLOR_ALIASES = {"grey": "gray", "multicolor": "multi", "multicolour": "multi"}

# our param -> the site's facet id, for the facets whose values are ids a result page lists
ID_FACETS = {"brand": "brand", "size": "size", "product_type": "attribute_1047"}
# every facet a named param covers: `filters` may not name them a second time
NAMED_FACETS = {"brand": "brand", "size": "size", "attribute_1047": "product_type", "floor": "gender",
                "range": "deal", "discount_band": "discount", "freshness_band": "new_in", "base_colour": "color",
                "currentprice": "min_price / max_price"}

REVIEW_SORTS = {"most_relevant": "relevancy:a1", "newest": "SubmissionTime:desc", "oldest": "SubmissionTime:asc",
                "highest_rated": "Rating:desc", "lowest_rated": "Rating:asc"}
SIMILAR_TYPES = {"similar": ("ymal", "pdp_ymal"), "goes_with": ("complementary", "pdp_comp")}   # (type, the page's scope header)
BRAND_GENDERS = {"women": 1340, "men": 1361}        # the A to Z brands page of each side (its category id)

_FACET_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
_FACET_VALUE_RE = re.compile(r"^[A-Za-z0-9_]{1,40}$")
MAX_FILTERS = 10


def resolve_color(value):
    """'black' / 'Grey' / a colour id from a result page's filters -> the site's base_colour id."""
    key = re.sub(r"[\s-]+", "_", (value or "").strip().lower())
    key = COLOR_ALIASES.get(key, key)
    if key in COLORS:
        return COLORS[key]
    if key.isdigit():
        return key
    raise ValueError("One of " + ", ".join(sorted(COLORS)) + ", or a colour id from a result's filters.")


def resolve_colors(value):
    """'black, navy' -> the site's base_colour ids, comma-joined."""
    ids = []
    for raw in (value or "").split(","):
        if raw.strip():
            number = resolve_color(raw)
            if number not in ids:
                ids.append(number)
    if not ids:
        raise ValueError("Give at least one colour.")
    return ",".join(ids[:MAX_FILTERS])


def resolve_filters(value):
    """The site's own refinement text, 'attribute_10140:3680|attribute_10150:7060,60770'
    (facet id, a colon, value ids joined by commas; facets joined by `|`) ->
    [(facet id, 'id,id')]. The ids are the ones a result page's `filters` list."""
    pairs, seen = [], set()
    for raw in (value or "").split("|"):
        item = raw.strip()
        if not item:
            continue
        facet, sep, values = item.partition(":")
        facet = facet.strip().lower()
        ids = [v.strip() for v in values.split(",") if v.strip()]
        if not sep or not _FACET_ID_RE.match(facet) or not ids or not all(_FACET_VALUE_RE.match(v) for v in ids):
            raise ValueError(f"{item!r} is not `<filter id>:<value id>[,<value id>]`; several filters "
                             "are joined by `|` (attribute_10140:3680|attribute_10150:7060). The ids are in a "
                             "result's `filters`.")
        if facet in NAMED_FACETS:
            raise ValueError(f"{facet} has its own param, `{NAMED_FACETS[facet]}`.")
        if not re.match(r"^attribute_\d+$", facet):
            raise ValueError(f"{facet} is not a filter id. The ids a result's `filters` give for this param "
                             "look like attribute_10140.")
        if facet in seen:
            raise ValueError(f"{facet} is named twice; join its values with commas.")
        seen.add(facet)
        pairs.append((facet, ",".join(ids)))
    if not pairs:
        raise ValueError("Give at least one `<filter id>:<value id>`.")
    if len(pairs) > MAX_FILTERS:
        raise ValueError(f"At most {MAX_FILTERS} filters per call.")
    return pairs


def resolve_ids(name):
    """A resolver for a comma list of value ids ('53, 13511' -> '53,13511')."""
    def resolver(value):
        ids = []
        for raw in (value or "").split(","):
            item = raw.strip()
            if not item:
                continue
            if not _FACET_VALUE_RE.match(item) or not item.isdigit():
                raise ValueError(f"{item!r} is not an id. Use the value ids a result's `filters` list "
                                 f"for `{name}`, comma-separated.")
            if item not in ids:
                ids.append(item)
        if not ids:
            raise ValueError("Give at least one id.")
        if len(ids) > 30:
            raise ValueError("At most 30 ids per call.")
        return ",".join(ids)
    return resolver

"""ASOS transport: plain curl_cffi with chrome TLS on the calls asos.com's
own pages make. No browser and no login. One session per request thread on
the exit config.ASOS_EXIT names (the server's own IP in production); a
retryable failure drops the session, so the retry rides a fresh connection.

Upstreams (every one answered 200 on 2026-12-10, sent as the page sends it):

  the listing API   /api/product/search/v2/
    ?q=<text>              a search: 72 rows a page on the site, `limit` up
                           to 200, and only the first 1,000 rows of a search
                           are served (the site's own page 15 is empty)
    categories/<id>        a category or brand page, walked to its end
    suggestions?q=         up to 10 search terms with their result counts
    Filters are query params named by facet id (brand=53,13511,
    base_colour=4, attribute_1047=8416, range=sale, floor=1001,
    discount_band=6, freshness_band=3), the price range is priceMin +
    priceMax, the sort is sort=freshness|priceasc|pricedesc. The page
    link's own `refine=` and `currentpricerange=` are ignored here.
  the product page  /<store>/prd/<id> and /<store>/grp/<id>
                    HTML whose scripts assign the product, its sizes with
                    price and stock, the rating summary, the description
                    and the looks (window.asos.pdp.config.*). An unknown
                    id is the site's 404 page. The country inside a store
                    is the `browseCountry` cookie.
  the catalogue API /api/product/catalogue/v4/
    stockprice?productIds  price and stock per size, up to 100 ids
    summaries?productIds   name, brand, images and sizes, up to 100 ids
                    Unknown ids are left out; none known answers [].
  the reviews API   /api/product/reviews/v1/products/<id>
                    up to 100 reviews a call with the product's review
                    statistics. An unknown product is answered like one
                    without reviews (no rows, no statistics).
  recommendations   /api/customer/recommendation/v4/customer/me/alike
                    needs the Bearer token of an anonymous visitor: 401
                    without it.
  the menu          /api/fashion/navigation/v2/tree/navigation
  the countries     /api/fashion/store/v2/stores/countries
  the brands page   /<store>/<side>/a-to-z-of-brands/cat/?cid=<id> (HTML,
                    window.asos.plp._data)

The anonymous token is what the site's own script earns in a hidden frame
(an OpenID "silent sign-in" with PKCE): GET my.asos.com/auth/connect/authorize
with prompt=none answers a redirect that carries a code, and POST
www.asos.com/auth/connect/token trades it for the token. Both are plain
HTTP. A token worked from another address than the one that earned it and
was still accepted 98 minutes after it was issued (its own claims say 24
hours); it is kept in one identity_pool.Pool for every thread and
re-earned when the site answers 401.

Failure taxonomy (scraper_errors, mapped to HTTP by route_glue):
  AsosUpstreamError  transport failure / 5xx / unexpected body      retryable
  AsosBlocked        401 / 403 / 429 / a page without its data      retryable
  AsosBadRequest     the site rejected the parameters (400)         never retried
  AsosNotFound       unknown product, group or category             never retried
"""
import base64
import hashlib
import json
import os
import threading
import uuid
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import config
import egress
import identity_pool
from asos import refs
from asos.refs import SITE
from scraper_errors import BadRequest, Blocked, NotFound, UpstreamError
from scraper_utils import retry, sessions

IMPERSONATE = "chrome"
API_TIMEOUT = 25
PAGE_TIMEOUT = 40            # a product page is ~500 KB

API = SITE + "/api"
SEARCH = API + "/product/search/v2/"
CATEGORIES = API + "/product/search/v2/categories/"
SUGGESTIONS = API + "/product/search/v2/suggestions"
STOCK_PRICE = API + "/product/catalogue/v4/stockprice"
SUMMARIES = API + "/product/catalogue/v4/summaries"
REVIEWS = API + "/product/reviews/v1/products/"
SIMILAR = API + "/customer/recommendation/v4/customer/me/alike"
NAVIGATION = API + "/fashion/navigation/v2/tree/navigation"
COUNTRIES = API + "/fashion/store/v2/stores/countries"
AUTHORIZE = "https://my.asos.com/auth/connect/authorize"
TOKEN = SITE + "/auth/connect/token"
TOKEN_REDIRECT = SITE + "/web/pages/blank-page.html"
TOKEN_SCOPE = "openid profile offline_access sensitive"

# The version stamp the site's pages add to their catalogue calls (the
# `keyStoreDataversion` cookie, 2026-12-10). The calls answer the same
# without it; it is sent because the page sends it.
KEY_STORE_DATA_VERSION = "7qyyrb1-46"
SITE_PAGE_SIZE = 72          # what a listing page of the site loads
MAX_PAGE_SIZE = 200          # the most the listing API returns (201, 500 and 1000 answer 200 rows)
MAX_SEARCH_ROWS = 1000       # a search serves its first 1,000 rows only (offset 999 -> 1 row, 1000 -> none)
MAX_REVIEWS_PAGE = 100       # limit=101 is refused with ERROR_PARAM_INVALID_LIMIT
MAX_SIMILAR = 50             # "Limit must therefore be less than or equal to '50'"
MAX_SUGGESTIONS = 10         # limit=50 answers 10
REVIEW_LOCALE_STORES = ("ES",)      # the stores whose page adds newLocaleMapping=true (window.asos.pdp.config.newLocaleMappingStores)

# ---- the headers of each kind of call, as the site's pages send them -------------------
# (samples/calls/*.request.json of the research, 2026-12-10). The session adds
# user-agent, the sec-ch-ua hints, accept-language and accept-encoding.

_XHR = {
    "accept": "application/json, text/plain, */*",
    "asos-c-plat": "web",
    "priority": "u=1, i",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
}
# the listing app (search and category pages)
LISTING_HEADERS = {**_XHR, "asos-c-name": "@asosteam/asos-web-product-listing-page", "asos-c-ver": "1.2.0-637-80aadb2d"}
# the header / menu every page carries (suggestions, the menu)
CHROME_HEADERS = {**_XHR, "asos-c-name": "@asosteam/asos-web-site-chrome-publisher", "asos-c-ver": "13.1.0-147-5077bbc2"}
# the product page's app (stock and price, summaries, reviews, recommendations, countries)
PRODUCT_HEADERS = {**_XHR, "asos-c-name": "asos-web-productpage", "asos-c-ver": "1.0.0-784-4f9aab60"}
# a page opened by its link
NAVIGATE_HEADERS = {
    "accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,image/jxl,image/avif,image/webp,image/apng,"
               "*/*;q=0.8,application/signed-exchange;v=b3;q=0.7"),
    "priority": "u=0, i",
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "none",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
}
# The sign-in frame. Sent with frame-style fetch headers (dest iframe, site
# same-site) the authorize call was refused 403 on 2 of 4 tries, with these
# it passed 12 of 12 (2026-12-10).
AUTHORIZE_HEADERS = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "referer": SITE + "/",
}
TOKEN_HEADERS = {
    "accept": "*/*",
    "content-type": "application/x-www-form-urlencoded;charset=utf-8",
    "origin": SITE,
    "priority": "u=1, i",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
}
PAGE_DATA_MARK = "window.asos.pdp.config"      # every product page carries it, the 404 page's config included
LISTING_DATA_MARK = "window.asos.plp._data"


class AsosUpstreamError(UpstreamError):
    """Transport failure, 5xx or an unexpected payload — retryable."""


class AsosBlocked(AsosUpstreamError, Blocked):
    """401 / 403 / 429, or a page without the data it should carry — retryable."""


class AsosBadRequest(BadRequest):
    """The site rejected the parameters (HTTP 400) — never retried."""


class AsosNotFound(NotFound):
    """No such product, group or category — never retried."""


# ---- sessions ------------------------------------------------------------------------

# One curl session per request thread (a curl handle must not be shared
# across threads). The thread-local holds the session only; the anonymous
# token lives in the pool below, shared by every thread.
_local = threading.local()


def _session():
    return sessions.thread_session(_local, lambda: egress.exit_session(config.ASOS_EXIT, impersonate=IMPERSONATE))


def _drop_session():
    """Close the thread's session so the retry rides a fresh connection / exit."""
    sessions.drop(_local)


def _retrying(fn):
    """fn() under the shared retry policy: only AsosUpstreamError (Blocked
    included) is retried; NotFound and BadRequest surface at once."""
    return retry.run(fn, config, AsosUpstreamError, lambda e: _drop_session())


# ---- one request ---------------------------------------------------------------------

def _error_message(resp):
    """What the site says about a refused call: the catalogue APIs answer
    [{"errorMessage": ...}], the recommendations API {"errors": {field: [text]}}."""
    try:
        body = resp.json()
    except Exception:
        return ""
    if isinstance(body, list) and body and isinstance(body[0], dict):
        return str(body[0].get("errorMessage") or body[0].get("errorCode") or "")[:200]
    if isinstance(body, dict) and isinstance(body.get("errors"), dict):
        for messages in body["errors"].values():
            if isinstance(messages, list) and messages:
                return str(messages[0])[:200]
    return ""


def _classify(resp, label):
    status = resp.status_code
    if status == 200:
        return
    if status == 400:
        raise AsosBadRequest(_error_message(resp) or f"the site rejected {label}")
    if status == 404:
        raise AsosNotFound(f"{label} not found")
    if status in (401, 403, 429):
        raise AsosBlocked(f"HTTP {status} for {label}")
    raise AsosUpstreamError(f"HTTP {status} for {label}")


def _send(method, url, label, headers, timeout=API_TIMEOUT, **kw):
    try:
        return _session().request(method, url, headers=headers, timeout=timeout, **kw)
    except Exception as e:
        raise AsosUpstreamError(f"request failed for {label}: {type(e).__name__}: {e}")


def _api_headers(base, referer, extra=None):
    """The headers of one data call: the app's own, a request id of its own
    (the page makes a new one for every call) and the page it came from."""
    return {**base, "asos-cid": str(uuid.uuid4()), "referer": referer, **(extra or {})}


def _get_json(url, params, label, headers):
    """GET -> the decoded JSON (an object or a list)."""
    def once():
        resp = _send("GET", url, label, headers, params=params)
        _classify(resp, label)
        try:
            return resp.json()
        except Exception:
            raise AsosBlocked(f"non-JSON answer for {label}: {resp.text[:120]!r}")
    return _retrying(once)


def _store_params(market, *names):
    """The store params a call takes, in the site's spelling."""
    values = {"store": market["store"], "lang": market["language"], "currency": market["currency"],
              "country": market["country"]}
    return {name: values[name] for name in names}


# ---- the listing API -----------------------------------------------------------------

def listing_params(market, offset, limit, sort=None, filters=(), price_min=None, price_max=None):
    """The query of one listing call, without its `q`: what the page sends
    (store, lang, currency, rowlength, channel, country, the version stamp,
    offset, limit) plus the refinements. `filters` is [(facet id, 'id,id')]."""
    params = {**_store_params(market, "store", "lang", "currency"), "rowlength": 4, "channel": "desktop-web",
              "country": market["country"], "keyStoreDataversion": KEY_STORE_DATA_VERSION,
              "offset": offset, "limit": min(limit, MAX_PAGE_SIZE)}
    if sort:
        params["sort"] = sort
    for facet, values in filters:
        params[facet] = values
    if price_min is not None:
        params["priceMin"] = price_min
    if price_max is not None:
        params["priceMax"] = price_max
    return params


def _listing(url, params, label, referer):
    payload = _get_json(url, params, label, _api_headers(LISTING_HEADERS, referer))
    if not isinstance(payload, dict) or "products" not in payload:
        raise AsosUpstreamError(f"{label} answered no product list: {str(payload)[:120]!r}")
    return payload


def fetch_search(market, text, params):
    """One page of a search. A word the site finds nothing for answers no
    rows (and its no-results page in `redirectUrl`)."""
    referer = refs.store_link(market, "/search/?q=" + quote(text))
    return _listing(SEARCH, {"q": text, **params}, f"search {text!r}", referer)


def fetch_category(market, category_id, params):
    """One page of a category or brand page. A category the site does not
    have answers no rows and an empty name."""
    return _listing(f"{CATEGORIES}{category_id}", params, f"category {category_id}",
                    refs.category_link(market, category_id))


def fetch_suggestions(market, text):
    params = {"store": market["store"], "lang": market["language"], "q": text, "country": market["country"],
              "limit": MAX_SUGGESTIONS}
    payload = _get_json(SUGGESTIONS, params, f"suggestions {text!r}",
                        _api_headers(CHROME_HEADERS, refs.store_link(market, "/")))
    if not isinstance(payload, dict) or not isinstance(payload.get("suggestionGroups"), list):
        raise AsosUpstreamError(f"suggestions answered no groups: {str(payload)[:120]!r}")
    return payload


# ---- pages ---------------------------------------------------------------------------

def _get_page(market, path, label, mark):
    """A page of a country's store -> (html, the link it ended on). The
    session's cookies are dropped first: the site writes the store it served
    into cookies (store, currency, language), and a set left by another
    country's page makes it answer the wrong store. `browseCountry` alone
    picks the country inside the store the path names."""
    url = refs.store_link(market, path)

    def once():
        sess = _session()
        try:
            sess.cookies.clear()
        except Exception:
            pass
        resp = _send("GET", url, label, NAVIGATE_HEADERS, timeout=PAGE_TIMEOUT,
                     cookies={"browseCountry": market["country"]}, allow_redirects=True)
        if resp.status_code == 404:
            raise AsosNotFound(f"{label} not found")
        if resp.status_code in (401, 403, 429):
            raise AsosBlocked(f"HTTP {resp.status_code} for {label}")
        if resp.status_code != 200:
            raise AsosUpstreamError(f"HTTP {resp.status_code} for {label}")
        text = resp.text
        if mark not in text:
            raise AsosBlocked(f"{label}: the page came without its data ({len(text)} bytes)")
        return text, str(resp.url)
    return _retrying(once)


def fetch_product_page(market, number, group=False):
    """A product's (or a group's) page. Unknown id -> NotFound (the site's 404 page)."""
    kind = "grp" if group else "prd"
    return _get_page(market, f"/{kind}/{number}", f"{'group' if group else 'product'} {number}", PAGE_DATA_MARK)


def fetch_brands_page(market, category_id):
    """The A to Z brands page of one side of the store (women's or men's)."""
    return _get_page(market, f"/a-to-z-of-brands/cat/?cid={category_id}", f"brands page {category_id}",
                     LISTING_DATA_MARK)


# ---- the catalogue API ---------------------------------------------------------------

def _ids(numbers):
    return ",".join(str(n) for n in numbers)


def fetch_stock_price(market, numbers):
    """Price and stock per size for up to 100 products -> the site's rows
    (unknown ids are left out; none known answers [])."""
    params = {"productIds": _ids(numbers), **_store_params(market, "store", "currency"),
              "keyStoreDataversion": KEY_STORE_DATA_VERSION, "country": market["country"]}
    payload = _get_json(STOCK_PRICE, params, f"stock and price of {_ids(numbers)[:60]}",
                        _api_headers(PRODUCT_HEADERS, refs.product_link(market, numbers[0])))
    if not isinstance(payload, list):
        raise AsosUpstreamError(f"stock and price answered no list: {str(payload)[:120]!r}")
    return payload


def fetch_summaries(market, numbers):
    """Name, brand, images and sizes for up to 100 products -> the site's rows."""
    params = {"store": market["store"], "keyStoreDataversion": KEY_STORE_DATA_VERSION, "productIds": _ids(numbers),
              "lang": market["language"], "expand": "variants", "country": market["country"]}
    payload = _get_json(SUMMARIES, params, f"summaries of {_ids(numbers)[:60]}",
                        _api_headers(PRODUCT_HEADERS, refs.product_link(market, numbers[0])))
    if not isinstance(payload, list):
        raise AsosUpstreamError(f"summaries answered no list: {str(payload)[:120]!r}")
    return payload


def fetch_reviews(market, number, offset, limit, sort, rating=None):
    """One page of a product's reviews with its review statistics."""
    params = {"offset": offset}
    if rating:
        params["filter"] = f"Rating:eq:{rating}"
    params.update({"limit": min(limit, MAX_REVIEWS_PAGE), "include": "Products", "store": market["store"],
                   "lang": market["language"], "filteredStats": "reviews", "sort": sort})
    if market["store"] in REVIEW_LOCALE_STORES:
        params["newLocaleMapping"] = "true"
    payload = _get_json(f"{REVIEWS}{number}", params, f"reviews of {number}",
                        _api_headers(PRODUCT_HEADERS, refs.product_link(market, number)))
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise AsosUpstreamError(f"reviews of {number} answered no list: {str(payload)[:120]!r}")
    return payload


def fetch_navigation(market):
    """The store's menu: the women's and the men's tree."""
    params = {"country": market["country"], "lang": market["language"], "keyStoreDataversion": KEY_STORE_DATA_VERSION}
    payload = _get_json(NAVIGATION, params, "menu", _api_headers(CHROME_HEADERS, refs.store_link(market, "/")))
    if not isinstance(payload, list):
        raise AsosUpstreamError(f"the menu answered no list: {str(payload)[:120]!r}")
    return payload


def fetch_countries():
    """Every country the site knows, with its store, currencies, languages and size schemas."""
    payload = _get_json(COUNTRIES, {"keyStoreDataversion": KEY_STORE_DATA_VERSION}, "countries",
                        _api_headers(PRODUCT_HEADERS, SITE + "/"))
    if not isinstance(payload, list):
        raise AsosUpstreamError(f"countries answered no list: {str(payload)[:120]!r}")
    return payload


# ---- the anonymous token and the recommendations ---------------------------------------

def _mint_token(key, hint):
    """Earn an anonymous visitor's token the way the site's own script does
    (two plain requests, on a session of their own)."""
    verifier = base64.urlsafe_b64encode(os.urandom(32)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    request_id = str(uuid.uuid4())
    state = base64.b64encode(json.dumps({"id": str(uuid.uuid4()), "meta": {"interactionType": "silent"}}).encode()).decode()
    query = {"client_id": "www", "scope": TOKEN_SCOPE, "redirect_uri": TOKEN_REDIRECT, "client-request-id": request_id,
             "response_mode": "fragment", "response_type": "code", "x-client-SKU": "msal.js.browser",
             "x-client-VER": "3.30.0", "client_info": "1", "code_challenge": challenge,
             "code_challenge_method": "S256", "prompt": "none", "nonce": str(uuid.uuid4()), "state": state,
             "acr_values": "urn:asos:loa:0fa"}
    sess = egress.exit_session(config.ASOS_EXIT, impersonate=IMPERSONATE)
    try:
        try:
            resp = sess.get(AUTHORIZE + "?" + urlencode(query), headers=AUTHORIZE_HEADERS, timeout=API_TIMEOUT,
                            allow_redirects=False)
        except Exception as e:
            raise AsosUpstreamError(f"the sign-in call failed: {type(e).__name__}: {e}")
        location = resp.headers.get("location") or ""
        code = (parse_qs(urlsplit(location).fragment).get("code") or parse_qs(urlsplit(location).query).get("code")
                or [None])[0]
        if not code:
            if resp.status_code in (401, 403, 429):
                raise AsosBlocked(f"HTTP {resp.status_code} for the sign-in call")
            raise AsosUpstreamError(f"the sign-in call answered no code (HTTP {resp.status_code})")
        body = urlencode({"client_id": "www", "redirect_uri": TOKEN_REDIRECT, "scope": TOKEN_SCOPE, "code": code,
                          "x-client-SKU": "msal.js.browser", "x-client-VER": "3.30.0",
                          "x-ms-lib-capability": "retry-after, h429", "code_verifier": verifier,
                          "grant_type": "authorization_code", "client_info": "1"})
        try:
            resp = sess.post(f"{TOKEN}?client-request-id={request_id}", data=body, timeout=API_TIMEOUT,
                             headers={**TOKEN_HEADERS, "referer": SITE + "/"})
        except Exception as e:
            raise AsosUpstreamError(f"the token call failed: {type(e).__name__}: {e}")
        if resp.status_code in (401, 403, 429):
            raise AsosBlocked(f"HTTP {resp.status_code} for the token call")
        try:
            token = resp.json().get("access_token")
        except Exception:
            token = None
        if resp.status_code != 200 or not token:
            raise AsosUpstreamError(f"the token call answered no token (HTTP {resp.status_code})")
        return token
    finally:
        sessions.close_quietly(sess)


# One token for every thread. It is re-earned when it is older than
# config.ASOS_TOKEN_MAX_AGE or when the site refuses it (401); min_interval
# keeps a run of refusals from earning one token per refusal.
_tokens = identity_pool.Pool("asos-anon-token", _mint_token, max_age=lambda: config.ASOS_TOKEN_MAX_AGE,
                             min_interval=lambda: config.ASOS_TOKEN_MIN_INTERVAL)


def fetch_similar(market, number, kind, scope, limit=MAX_SIMILAR):
    """The products the site recommends beside one product (`kind` is the
    site's type: ymal = "you might also like", complementary = what goes
    with it). An unknown product answers no rows."""
    label = f"recommendations for {number}"
    params = {"productids": number, "type": kind, "expand": "products", "limit": min(limit, MAX_SIMILAR),
              **_store_params(market, "store", "country", "currency", "lang"),
              "keyStoreDataversion": KEY_STORE_DATA_VERSION}
    refused = []

    def once():
        ident = _tokens.get(replace=refused[-1]) if refused else _tokens.get()
        headers = _api_headers(PRODUCT_HEADERS, refs.product_link(market, number),
                               {"asos-c-recs-scope": scope, "authorization": f"Bearer {ident.value}"})
        resp = _send("GET", SIMILAR, label, headers, params=params)
        if resp.status_code == 401:
            refused.append(ident)
            raise AsosBlocked(f"the site refused the visitor token for {label}")
        _classify(resp, label)
        try:
            payload = resp.json()
        except Exception:
            raise AsosBlocked(f"non-JSON answer for {label}: {resp.text[:120]!r}")
        if not isinstance(payload, dict) or not isinstance(payload.get("recommendations"), list):
            raise AsosUpstreamError(f"{label} answered no list: {str(payload)[:120]!r}")
        return payload
    return _retrying(once)

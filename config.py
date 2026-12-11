"""Configuration for the ASOS Scraper. Everything can be set with an environment
variable; the defaults work out of the box.

    PORT         port the API listens on (default 8000)
    ASOS_PROXY   not needed: ASOS answers your own connection. Set it only to send
                 every request through a proxy, e.g. http://user:pass@host:port
                 (default: none)
    CACHE        0 fetches anew on every call (default 1: an answer is kept in memory for
                 a while)

Everything else below is a plain constant with a working default.
"""
import os

PORT = int(os.environ.get("PORT", "8000"))

ASOS_PROXY = os.environ.get("ASOS_PROXY") or None


# ---- what the code reads off config: defaults for a direct run ----
ASOS_CONTEXT_PRICES = False      # True adds `other_prices` to a listing row: its price in the ASOS app's early-access sale
ASOS_DEFAULT_COUNTRY = 'US'      # the store a call without `country` reads: the US store, in USD
ASOS_EXIT = ASOS_PROXY      # the exit every session leaves through: your proxy, or direct
ASOS_REVIEWER_NICKNAMES = True   # False leaves each review's `nickname` empty
ASOS_SIZE_BARCODES = True        # False leaves each size's `sku` and `ean` empty
ASOS_TOKEN_MAX_AGE = 3000        # seconds one visitor token (Similar Products) is used before a new one is earned
ASOS_TOKEN_MIN_INTERVAL = 30     # seconds between two new tokens after the site refused one
CACHE_ENABLED = os.environ.get("CACHE", "1").lower() not in ("0", "false", "no", "off")   # answers kept in memory for a while (cache.py)
MAX_RETRIES = 3
RETRY_BACKOFF = 2

"""Use the scraper straight from Python, no server needed.

    python main.py

Each call validates its params with the same schema the API uses (so the
defaults apply) and returns the same JSON the API does, except that a list
keeps its `pagination` block instead of next / previous links. The results
are written to output/*.json.
"""
import json
import os

from asos import api, schemas
from schema_fields import load_query

os.makedirs("output", exist_ok=True)


def run(schema_cls, impl, **params):
    data, error = load_query(schema_cls, {k: str(v) for k, v in params.items()})
    if error:
        raise ValueError(error)
    return impl(**data)


def save(name, data):
    path = os.path.join("output", name)
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"saved {path}")


if __name__ == "__main__":
    # One product in full: price, stock and seller per size, description, materials,
    # rating with its top reviews, images, video and the other colours
    save("products_details.json", run(schemas.ProductDetailsSchema, api.products_details, product='204598957'))

    # The search box's suggestions for "nik", each with its number of results
    save("search_suggestions.json", run(schemas.SuggestionsSchema, api.search_suggestions, query='nik'))

    # The first 72 products of a search, with every filter the result offers
    save("products_search.json", run(schemas.ProductsSearchSchema, api.products_search, query='nike air force 1'))

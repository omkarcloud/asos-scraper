"""Offline tests for the /asos/* request schemas."""
import pytest

from asos import schemas
from schema_fields import load_query


def ok(schema, **query):
    data, error = load_query(schema, query)
    assert error is None, error
    return data


def bad(schema, field, **query):
    data, error = load_query(schema, query)
    assert data is None and field in error["errors"], error
    return error["errors"][field][0]


def test_search_defaults():
    data = ok(schemas.ProductsSearchSchema, query="  maxi   dress ")
    assert data["query"] == "maxi dress" and data["page"] == 1 and data["sort"] == "recommended"
    assert data["country"] == "US"
    assert all(data[key] is None for key in ("min_price", "max_price", "gender", "deal", "discount", "new_in",
                                             "color", "brand", "size", "product_type", "filters"))


def test_search_accepts_every_filter():
    data = ok(schemas.ProductsSearchSchema, query="dress", page="3", sort="PRICE_LOW_TO_HIGH", min_price="10",
              max_price="80.5", gender="Women", deal="sale", discount="60_or_more", new_in="last_7_days",
              color="Black, grey", brand="53, 13511", size="5179", product_type="8416",
              filters="attribute_10140:3680|attribute_10150:7060,60770", country="gb")
    assert data["page"] == 3 and data["sort"] == "price_low_to_high" and data["country"] == "GB"
    assert (data["min_price"], data["max_price"]) == (10.0, 80.5)
    assert (data["gender"], data["deal"], data["discount"], data["new_in"]) == ("women", "sale", "60_or_more", "last_7_days")
    assert data["color"] == "4,16" and data["brand"] == "53,13511" and data["size"] == "5179"
    assert data["product_type"] == "8416"
    assert data["filters"] == [("attribute_10140", "3680"), ("attribute_10150", "7060,60770")]


def test_an_empty_sort_or_country_is_the_default():
    data = ok(schemas.ProductsSearchSchema, query="dress", sort="", country="")
    assert data["sort"] == "recommended" and data["country"] == "US"


@pytest.mark.parametrize("field,query,says", [
    ("query", {}, "Missing data"),
    ("sort", {"query": "d", "sort": "cheapest"}, "Must be one of: recommended, newest, price_low_to_high, price_high_to_low."),
    ("gender", {"query": "d", "gender": "kids"}, "Must be one of: women, men, unisex."),
    ("deal", {"query": "d", "deal": "outlet"}, "Must be one of"),
    ("discount", {"query": "d", "discount": "70"}, "Must be one of"),
    ("new_in", {"query": "d", "new_in": "last_week"}, "Must be one of"),
    ("color", {"query": "d", "color": "teal"}, "One of auburn, black"),
    ("brand", {"query": "d", "brand": "nike"}, "'nike' is not an id"),
    ("size", {"query": "d", "size": "XL"}, "is not an id"),
    ("filters", {"query": "d", "filters": "brand:53"}, "brand has its own param, `brand`"),
    ("filters", {"query": "d", "filters": "length:maxi"}, "is not a filter id"),
    ("filters", {"query": "d", "filters": "attribute_10140"}, "is not `<filter id>:<value id>"),
    ("min_price", {"query": "d", "min_price": "-1"}, "greater than or equal to 0"),
    ("min_price", {"query": "d", "min_price": "90", "max_price": "10"}, "min_price is above max_price."),
    ("page", {"query": "d", "page": "0"}, "greater than or equal to 1"),
    ("country", {"query": "d", "country": "usa"}, "two-letter country code"),
    ("country", {"query": "d", "country": "cu"}, "ASOS does not sell to CU"),
    ("limit", {"query": "d", "limit": "10"}, "Unknown"),
])
def test_search_rejects(field, query, says):
    assert says in bad(schemas.ProductsSearchSchema, field, **query)


def test_category_takes_an_id_or_a_link():
    assert ok(schemas.CategoryProductsSchema, category="4209")["category"] == "4209"
    link = "https://www.asos.com/us/men/a-to-z-of-brands/nike/cat/?cid=4766"
    data = ok(schemas.CategoryProductsSchema, category=link, sort="newest", brand="18")
    assert data["category"] == "4766" and data["sort"] == "newest" and data["brand"] == "18"
    assert "Not a category id or category link" in bad(schemas.CategoryProductsSchema, "category", category="shoes")
    assert "not an asos.com link" in bad(schemas.CategoryProductsSchema, "category",
                                         category="https://example.com/cat/?cid=4209")
    assert "Missing data" in bad(schemas.CategoryProductsSchema, "category")


def test_product_takes_an_id_a_product_link_or_a_group_link():
    assert ok(schemas.ProductDetailsSchema, product="209863452") == {"product": "id:209863452", "country": "US"}
    link = "https://www.asos.com/us/asos-design/a-dress/prd/209863452#colourWayId-209863458"
    assert ok(schemas.ProductDetailsSchema, product=link, country="de") == {"product": "prd:209863452", "country": "DE"}
    assert ok(schemas.ProductDetailsSchema, product="https://www.asos.com/us/a/b/grp/210940467")["product"] == "grp:210940467"
    assert "Not a product id or product link" in bad(schemas.ProductDetailsSchema, "product", product="a dress")
    assert "not an asos.com link" in bad(schemas.ProductDetailsSchema, "product",
                                         product="https://www.zara.com/us/x/prd/209863452")
    assert "Missing data" in bad(schemas.ProductDetailsSchema, "product")


def test_bulk():
    data = ok(schemas.ProductsBulkSchema, products="209863452, https://www.asos.com/us/a/prd/21586202, 209863452")
    assert data == {"products": ["209863452", "21586202"], "country": "US"}
    # a list pasted one id per line (the field collapses the line break into a space)
    assert ok(schemas.ProductsBulkSchema, products="209863452\n21586202")["products"] == ["209863452", "21586202"]
    many =",".join(str(200000000 + i) for i in range(101))
    assert "At most 100" in bad(schemas.ProductsBulkSchema, "products", products=many)
    assert "'abc'" in bad(schemas.ProductsBulkSchema, "products", products="209863452,abc")
    assert "group" in bad(schemas.ProductsBulkSchema, "products", products="https://www.asos.com/us/a/b/grp/210940467")


def test_reviews():
    data = ok(schemas.ProductReviewsSchema, product="209863452")
    assert data == {"product": "209863452", "page": 1, "sort": "most_relevant", "rating": None, "country": "US"}
    data = ok(schemas.ProductReviewsSchema, product="209863452", page="2", sort="lowest_rated", rating="1")
    assert (data["page"], data["sort"], data["rating"]) == (2, "lowest_rated", 1)
    assert "Must be one of: most_relevant, newest, oldest, highest_rated, lowest_rated." in bad(
        schemas.ProductReviewsSchema, "sort", product="209863452", sort="best")
    assert bad(schemas.ProductReviewsSchema, "rating", product="209863452", rating="6")
    assert "group of products" in bad(schemas.ProductReviewsSchema, "product",
                                      product="https://www.asos.com/us/a/b/grp/210940467")


def test_similar():
    assert ok(schemas.ProductSimilarSchema, product="209863452")["type"] == "similar"
    assert ok(schemas.ProductSimilarSchema, product="209863452", type="Goes_With")["type"] == "goes_with"
    assert "Must be one of: similar, goes_with." in bad(schemas.ProductSimilarSchema, "type", product="209863452",
                                                        type="alike")


def test_lists_and_suggestions():
    assert ok(schemas.CountrySchema) == {"country": "US"}
    assert ok(schemas.BrandsListSchema) == {"gender": "women", "country": "US"}
    assert ok(schemas.BrandsListSchema, gender="MEN", country="au") == {"gender": "men", "country": "AU"}
    assert "Must be one of: women, men." in bad(schemas.BrandsListSchema, "gender", gender="kids")
    assert ok(schemas.SuggestionsSchema, query="dre") == {"query": "dre", "country": "US"}
    assert "Missing data" in bad(schemas.SuggestionsSchema, "query")
    assert ok(schemas.EmptySchema) == {}
    assert "Unknown" in bad(schemas.EmptySchema, "country", country="us")


def test_every_field_has_a_description():
    for name in dir(schemas):
        schema = getattr(schemas, name)
        if isinstance(schema, type) and issubclass(schema, schemas.BaseSchema) and schema is not schemas.BaseSchema:
            for field_name, field in schema().fields.items():
                assert field.metadata.get("description"), f"{name}.{field_name}"

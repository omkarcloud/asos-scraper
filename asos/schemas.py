"""Marshmallow request schemas for every /asos/* route.

ONE param per input (never a sibling `url` / `id` pair):

    product    a product id (209863452) OR an asos.com product link
               (.../prd/209863452); products/details also takes a group
               link (.../grp/210940467)
    products   up to 100 of those, comma-separated
    category   a category id (4209) OR an asos.com category or brand page
               link (its `cid`)
    country    the two-letter country the store is read for (us, gb, de,
               ...): it sets the store, the currency and the language.
               /asos/countries/list has every country the site sells to.

The two listing routes (products/search, categories/products) share the
sort and every filter: the named ones take words (gender, deal, discount,
new_in, color), brand / size / product_type take the value ids a result's
`filters` list, and `filters` takes any other filter of a result as the
site writes it (attribute_10140:3680). A page is 72 rows, as on the site.
"""
from marshmallow import ValidationError, validates_schema

import config
from asos import refs
from schema_fields import BaseSchema, ChoiceField, PageField, PositiveInt, Price, QueryField, RefField, StrippedString

MAX_PAGE = 1000             # a page past the end is an empty page (a search ends after page 14, a category where it ends)
MAX_REVIEWS_PAGE = 1000


class ProductRefField(RefField):
    resolver = staticmethod(refs.resolve_product)


class ProductIdRefField(RefField):
    """A product only (an endpoint that cannot answer for a group)."""
    resolver = staticmethod(refs.resolve_product_id)


class ProductsRefField(RefField):
    resolver = staticmethod(refs.resolve_products)


class CategoryRefField(RefField):
    resolver = staticmethod(refs.resolve_category)


class CountryField(StrippedString):
    """A two-letter country ASOS sells to; the default is config.ASOS_DEFAULT_COUNTRY."""

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("load_default", lambda: config.ASOS_DEFAULT_COUNTRY)
        kwargs.setdefault("metadata", {"description": (
            "Two-letter country the store is read for (us, gb, de, fr, au, ...). It sets the store, the currency "
            "and the language of the answer. Default: us. /asos/countries/list has every country.")})
        super().__init__(**kwargs)

    def _deserialize(self, value, attr, data, **kwargs):
        value = super()._deserialize(value, attr, data, **kwargs)
        code = (value or config.ASOS_DEFAULT_COUNTRY).upper()
        if len(code) != 2 or not code.isalpha():
            raise ValidationError("Must be a two-letter country code (us, gb, de).")
        try:
            refs.market(code)
        except ValueError as e:
            raise ValidationError(str(e))
        return code


class DefaultedChoice(ChoiceField):
    """A choice whose empty value means its default, as a missing one does
    (StrippedString hands back None for `?sort=`)."""

    def _deserialize(self, value, attr, data, **kwargs):
        value = super()._deserialize(value, attr, data, **kwargs)
        if value is None and isinstance(self.load_default, str):
            return self.load_default
        return value


class OptionalRef(RefField):
    """A RefField that may be left out."""

    def __init__(self, resolver, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("load_default", None)
        super().__init__(resolver=resolver, **kwargs)


def _words(values):
    return ", ".join(values)


class _ListingSchema(BaseSchema):
    """What products/search and categories/products share."""
    page = PageField(max_page=MAX_PAGE, metadata={"description": "Page number, 72 products a page. Default 1."})
    sort = DefaultedChoice(list(refs.SORTS), load_default="recommended", metadata={
        "description": f"Order of the products: {_words(refs.SORTS)}. Default recommended."})
    min_price = Price(metadata={"description": "Lowest price, in the country's currency."})
    max_price = Price(metadata={"description": "Highest price, in the country's currency."})
    gender = ChoiceField(list(refs.GENDERS), metadata={"description": f"One of: {_words(refs.GENDERS)}."})
    deal = ChoiceField(list(refs.DEALS), metadata={
        "description": "sale = marked-down products only, new_season = full-price new season products only."})
    discount = ChoiceField(list(refs.DISCOUNTS), metadata={
        "description": f"How far a product is marked down, in percent: {_words(refs.DISCOUNTS)}."})
    new_in = ChoiceField(list(refs.NEW_IN), metadata={
        "description": f"Products added: {_words(refs.NEW_IN)}."})
    color = OptionalRef(refs.resolve_colors, metadata={
        "description": f"One or more colours, comma-separated: {_words(sorted(refs.COLORS))}."})
    brand = OptionalRef(refs.resolve_ids("brand"), metadata={
        "description": "One or more brand ids, comma-separated (53 = ASOS DESIGN). A result's `filters` list the "
                       "brands of that result with their ids."})
    size = OptionalRef(refs.resolve_ids("size"), metadata={
        "description": "One or more size ids, comma-separated, as a result's `filters` list them."})
    product_type = OptionalRef(refs.resolve_ids("product_type"), metadata={
        "description": "One or more product type ids, comma-separated (8416 = Dresses), as a result's `filters` list them."})
    filters = OptionalRef(refs.resolve_filters, metadata={
        "description": "Any other filter of a result, written `<filter id>:<value id>` as the result's `filters` "
                       "give it (attribute_10140:3680 = maxi length). Several values of one filter are joined by "
                       "commas, several filters by `|`."})
    country = CountryField()

    @validates_schema
    def _price_range(self, data, **kwargs):
        low, high = data.get("min_price"), data.get("max_price")
        if low is not None and high is not None and low > high:
            raise ValidationError("min_price is above max_price.", "min_price")


class ProductsSearchSchema(_ListingSchema):
    query = QueryField(max_length=150, metadata={
        "description": "What to search for (dress, nike air force 1). The site serves the first 1,000 products of a search."})


class CategoryProductsSchema(_ListingSchema):
    category = CategoryRefField(metadata={
        "description": "A category id (4209) or an asos.com category or brand page link. /asos/categories/list and "
                       "/asos/brands/list have the ids."})


class ProductDetailsSchema(BaseSchema):
    product = ProductRefField(metadata={
        "description": "A product id (209863452) or an asos.com product link. A group link (.../grp/210940467) "
                       "answers the group with its products."})
    country = CountryField()


class ProductsBulkSchema(BaseSchema):
    products = ProductsRefField(metadata={
        "description": "Up to 100 product ids or product links, comma-separated."})
    country = CountryField()


class ProductReviewsSchema(BaseSchema):
    product = ProductIdRefField(metadata={"description": "A product id (209863452) or an asos.com product link."})
    page = PageField(max_page=MAX_REVIEWS_PAGE, metadata={"description": "Page number, 100 reviews a page. Default 1."})
    sort = DefaultedChoice(list(refs.REVIEW_SORTS), load_default="most_relevant", metadata={
        "description": f"Order of the reviews: {_words(refs.REVIEW_SORTS)}. Default most_relevant."})
    rating = PositiveInt(max_value=5, load_default=None, metadata={
        "description": "Only the reviews with this many stars (1 to 5)."})
    country = CountryField()


class ProductSimilarSchema(BaseSchema):
    product = ProductIdRefField(metadata={"description": "A product id (209863452) or an asos.com product link."})
    type = DefaultedChoice(list(refs.SIMILAR_TYPES), load_default="similar", metadata={
        "description": "similar = the site's \"you might also like\", goes_with = what it suggests wearing with "
                       "the product. Default similar."})
    country = CountryField()


class CountrySchema(BaseSchema):
    country = CountryField()


class BrandsListSchema(BaseSchema):
    gender = DefaultedChoice(list(refs.BRAND_GENDERS), load_default="women", metadata={
        "description": "Which side of the store: women or men. Default women."})
    country = CountryField()


class SuggestionsSchema(BaseSchema):
    query = QueryField(max_length=150, metadata={"description": "The start of a search (dre, nik)."})
    country = CountryField()


class EmptySchema(BaseSchema):
    """An endpoint without params."""

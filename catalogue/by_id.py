"""
A list's query grouped by the product's id alone.

ProductQuerySet.with_prices works each product's prices out from its shops' listings, so the database groups the
listings by product. Django spells the group out as every field of the product (forty of them) and every expression the
list is ordered by. SQLite then worked each of those out for every shop's price of every product, the name patterns of
a search's Best match order among them, and sorted the lot, before picking the 24 products of a page. Searches took 1.2
to 1.3 seconds on the live server, a third of the website's time (Server health, 30 Dec 2026).

A product's id settles all its other fields, and its set's and game's, so grouping by the id alone makes the same groups.
SQLite, the site's database, takes that as it stands. Only for a query over products whose expressions outside its counts
and sums read the product, its set or its game (or a query of their own), never one listing's fields.
"""

from django.db.models.sql import Query


def query_class(base):
    """``base``, a query class, whose SQL groups by the first column of its model's table that is its key."""

    class ById(base):
        def get_compiler(self, using=None, connection=None, elide_empty=True):
            made = super().get_compiler(using, connection, elide_empty)
            if made.connection.vendor != "sqlite":
                return made

            def get_group_by(extra_select, order_by):
                if self.group_by is None:
                    return []   # nothing counted or summed: no groups
                return [made.compile(self.model._meta.pk.get_col(self.get_initial_alias()))]

            made.get_group_by = get_group_by
            return made

    return ById


BY_ID = query_class(Query)


def by_id(products):
    """``products`` (a ProductQuerySet), its groups made by the product's id alone."""
    products = products.all()
    rows_as = products._iterable_class
    products.query = products.query.chain(BY_ID)   # which has a list of plain values come back as dictionaries
    products._iterable_class = rows_as
    return products

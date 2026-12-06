"""
The partners shown by their logos in a row on the home page (catalogue.Partner, added in Admin).

The owner, 3 Nov 2026, with Zatu Games' logo and brand rules: "add a partners section on the website so that we can
ask the same back". The row is read from the shared cache, so the home page gains no query: remember() builds it from
the database (two queries) when a partner is saved or deleted, and from warm_pages every five minutes, so an emptied
cache (a deploy) hides the row for a few minutes at most. With no partner shown there is no row at all, so nothing is
claimed on the page until the owner adds one.

Each is a dict of what the template needs: ``name``, ``url`` (where the logo links), ``logo`` (the picture's address)
and its ``width`` and ``height``, so the picture keeps its own proportions.
"""

from django.core.cache import cache

KEY = "partners-shown"


def site(url):
    """A web address's site, without "www.", for telling whether a link goes to a shop."""
    from urllib.parse import urlsplit

    return (urlsplit(url or "").hostname or "").lower().removeprefix("www.")


def tracked(link, shops, retailer=None):
    """Where a partner's logo links: through its shop's affiliate link format when the link goes to that shop's
    site, as every buy link does, so a visit from the row is credited. Zatu's goes through Impact (the owner,
    6 Dec 2026: the partners link "is currently a plain link to https://zatu.com/ with no tracking"). ``shops`` is
    {site: shop} for the shops with a format; the partner's own shop is used when it has one."""
    shop = retailer if retailer is not None and retailer.affiliate_url_template.strip() else shops.get(site(link))
    if shop is None or site(link) != site(shop.website):
        return link
    return shop.outbound_url(link)


def remember():
    from catalogue.models import Partner, Retailer

    shown = []
    shops = None
    for partner in Partner.objects.filter(is_shown=True).select_related("retailer"):
        if partner.logo and partner.link:
            if shops is None:
                shops = {site(shop.website): shop for shop in Retailer.objects.exclude(affiliate_url_template="")}
            shown.append({"name": partner.display_name, "url": tracked(partner.link, shops, partner.retailer),
                          "logo": partner.logo.url, "width": partner.logo_width, "height": partner.logo_height})
    cache.set(KEY, shown, None)
    return shown


def current():
    return cache.get(KEY) or []

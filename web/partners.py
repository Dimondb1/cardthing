"""
The partners shown by their logos in a row on the home page (catalogue.Partner, added in Admin).

The owner, 3 Nov 2026, with Zatu Games' logo and brand rules: "add a partners section on the website so that we can
ask the same back". The row is read from the shared cache, so the home page gains no query: remember() builds it from
the database (two queries) when a partner is saved or deleted, and from warm_pages every five minutes, so an emptied
cache (a deploy) hides the row for a few minutes at most. With no partner shown there is no row at all, so nothing is
claimed on the page until the owner adds one.

Each is a dict of what the template needs: ``name``, ``url`` (where the logo links), ``logo`` (the picture's address)
and its ``width`` and ``height``, so the picture keeps its own proportions; and, where smaller copies could be made,
``srcset`` and ``sizes`` for them.
"""

from django.core.cache import cache

KEY = "partners-shown"
# A logo is drawn 120px wide (tokens.css --partner-logo): copies for 1x, 2x and 3x screens, so a browser never loads an
# upload of 500px or more to draw it (the owner's PageSpeed brief, 21 Dec 2026, of Zatu's logo).
SIZED_WIDTHS = (120, 240, 360)
SIZES = "7.5rem"


def sized_copies(logo, width):
    """``srcset`` for an uploaded ``logo`` ``width`` pixels wide: WebP copies at SIZED_WIDTHS beside it in the media
    folder (partners/sized/), each made the first time it is wanted, then the upload itself. Empty where the upload
    cannot be read as a picture (an SVG, say) or is no wider than the smallest copy. The copies are scaled, never
    recoloured: a partner's brand rules ask for its logo as it is."""
    import io
    from pathlib import PurePosixPath

    from django.core.files.base import ContentFile
    from django.core.files.storage import default_storage
    from PIL import Image

    wanted = [each for each in SIZED_WIDTHS if each < (width or 0)]
    if not wanted:
        return ""
    stem = PurePosixPath(logo.name).stem
    found = []
    picture = None
    try:
        for each in wanted:
            name = f"partners/sized/{stem}-{each}.webp"
            if not default_storage.exists(name):
                if picture is None:
                    with logo.open("rb") as upload:
                        picture = Image.open(upload)
                        picture.load()
                    picture = picture.convert("RGBA")
                copy = picture.resize((each, max(1, round(picture.height * each / picture.width))), Image.LANCZOS)
                out = io.BytesIO()
                copy.save(out, "WEBP", lossless=True, method=4)
                name = default_storage.save(name, ContentFile(out.getvalue()))
            found.append(f"{default_storage.url(name)} {each}w")
    except Exception:   # an upload that is not a picture Pillow reads: the upload alone, as before
        return ""
    return ", ".join(found + [f"{logo.url} {width}w"])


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
            srcset = sized_copies(partner.logo, partner.logo_width)
            shown.append({"name": partner.display_name, "url": tracked(partner.link, shops, partner.retailer),
                          "logo": partner.logo.url, "width": partner.logo_width, "height": partner.logo_height,
                          "srcset": srcset, "sizes": SIZES if srcset else ""})
    cache.set(KEY, shown, None)
    return shown


def current():
    return cache.get(KEY) or []

"""
Template tag for editable site wording.

    {% load sitecopy %}
    {% copy "home.hero.title" %}
    {% copy "product.buy.button" price=listing.delivered_price|gbp retailer=listing.retailer.name %}
    {% copy "home.hero.subtitle" as subtitle %}{% if subtitle %}<p>{{ subtitle }}</p>{% endif %}
    {% copy "about.compare.how.1" as step %}{{ step|site_links }}
"""

from django import template

from content import category_text, service

register = template.Library()


@register.simple_tag(takes_context=True, name="copy")
def copy_tag(context, key, **values):
    return service.render(key, store=context.get("site_content"), **values)


@register.filter
def site_links(text):
    """One line of wording as safe HTML, each [words](/page/) in it a link to that page of this site and anything else
    escaped (content/category_text.py linked)."""
    return category_text.linked(str(text))

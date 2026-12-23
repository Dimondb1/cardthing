"""A shop's delivery figures in Admin are typed as text: a browser changes a number box scrolled over, and £100 for Free
delivery over was stored as £99.75 twice (a tester, 23 Dec 2026)."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from .testing import make_retailer


@override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
class MoneyBoxTests(TestCase):
    def test_no_number_box_and_what_is_typed_is_stored(self):
        self.client.force_login(get_user_model().objects.create_superuser("ben", "ben@example.com", "pw"))
        shop = make_retailer("Inferno", delivery_cost=Decimal("3.50"), free_delivery_over=Decimal("100.00"))
        url = reverse("admin:catalogue_retailer_change", args=[shop.pk])
        response = self.client.get(url)
        for name in ("delivery_cost", "delivery_cost_up_to", "free_delivery_over"):
            self.assertContains(response, f'<input type="text" name="{name}"')
        form = response.context["adminform"].form
        data = {name: value for name in form.fields if (value := form[name].value()) not in (None, False)}
        for inline in response.context["inline_admin_formsets"]:
            data |= {f"{inline.formset.prefix}-{key}": value for key, value in
                     (("TOTAL_FORMS", 0), ("INITIAL_FORMS", 0))}
        self.client.post(url, {**data, "free_delivery_over": "100"})
        shop.refresh_from_db()
        self.assertEqual(shop.free_delivery_over, Decimal("100"))
        self.client.post(url, {**data, "free_delivery_over": "a hundred"})
        shop.refresh_from_db()
        self.assertEqual(shop.free_delivery_over, Decimal("100"))

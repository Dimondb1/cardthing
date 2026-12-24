"""A page is never lost to the write that renews the admin sign-in (ripraptor/sessions.py): a tester signed in to Admin
met a bare "Bad Request (400)" on /search/voice/ and /weekly/, 23 and 24 Dec 2026."""

from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.base import UpdateError
from django.contrib.sessions.exceptions import SessionInterrupted
from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from django.urls import reverse

from ripraptor.sessions import SessionMiddleware

SAVE = "django.contrib.sessions.backends.db.SessionStore.save"


class SignInRenewalTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(get_user_model().objects.create_superuser("owner", "owner@example.com", "x"))

    def test_a_page_opens_when_the_sign_in_cannot_be_renewed(self):
        with mock.patch(SAVE, side_effect=UpdateError), self.assertLogs("catalogue.sessions", "WARNING"):
            response = self.client.get(reverse("web:weekly"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "site-footer")

    def test_a_change_that_could_not_be_kept_is_still_an_error(self):
        request = RequestFactory().get("/admin/")
        request.session = self.client.session
        request.session["choice"] = "kept"
        with mock.patch(SAVE, side_effect=UpdateError), self.assertRaises(SessionInterrupted):
            SessionMiddleware(lambda _request: None).process_response(request, HttpResponse())

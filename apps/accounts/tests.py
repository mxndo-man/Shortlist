from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class SignUpViewTests(TestCase):
    def test_signup_page_renders_turnstile_captcha(self):
        response = self.client.get(reverse("accounts:signup"))

        self.assertContains(response, 'class="cf-turnstile"')
        self.assertContains(response, "https://challenges.cloudflare.com/turnstile/v0/api.js")

    def test_login_page_does_not_render_turnstile_captcha(self):
        response = self.client.get(reverse("login"))

        self.assertNotContains(response, "cf-turnstile")

    def test_signup_logs_user_in_and_redirects_home(self):
        with patch("django_cf_turnstile.fields.TurnstileCaptchaField.validate"):
            response = self.client.post(
                reverse("accounts:signup"),
                {
                    "email": "new-user@example.com",
                    "username": "new-user",
                    "password1": "Strong-password-834!",
                    "password2": "Strong-password-834!",
                },
            )

        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        user = get_user_model().objects.get(username="new-user")
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.http import urlsafe_base64_encode


class SignUpViewTests(TestCase):
    def test_signup_logs_user_in_and_redirects_home(self):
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

    def test_right_after_signing_up_the_home_page_opens(self):
        # #47 from the user's side: no detour through the log-in page.
        response = self.client.post(
            reverse("accounts:signup"),
            {
                "email": "fresh@example.com",
                "username": "fresh",
                "password1": "Strong-password-834!",
                "password2": "Strong-password-834!",
            },
            follow=True,
        )
        self.assertEqual(response.redirect_chain, [(reverse("home"), 302)])
        self.assertTemplateUsed(response, "pages/home.html")
        self.assertTrue(response.context["user"].is_authenticated)

    def test_a_failed_sign_up_logs_nobody_in(self):
        response = self.client.post(
            reverse("accounts:signup"),
            {
                "email": "fresh@example.com",
                "username": "fresh",
                "password1": "Strong-password-834!",
                "password2": "a-different-password",
            },
        )
        self.assertEqual(response.status_code, 200)  # the form again, with the error
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertFalse(get_user_model().objects.filter(username="fresh").exists())

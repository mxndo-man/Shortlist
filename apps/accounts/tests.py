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


class PasswordResetTests(TestCase):
    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"
    )
    def test_password_reset_sends_email_to_account_email(self):
        user = get_user_model().objects.create_user(
            username="reset-user",
            email="reset-user@example.com",
            password="Strong-password-834!",
        )

        response = self.client.post(
            reverse("password_reset"),
            {"email": user.email},
        )

        self.assertRedirects(
            response,
            reverse("password_reset_done"),
            fetch_redirect_response=False,
        )
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("reset/", mail.outbox[0].body)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"
    )
    def test_password_reset_does_not_send_email_for_unknown_address(self):
        response = self.client.post(
            reverse("password_reset"),
            {"email": "not-a-user@example.com"},
        )

        self.assertRedirects(
            response,
            reverse("password_reset_done"),
            fetch_redirect_response=False,
        )
        self.assertEqual(len(mail.outbox), 0)

    def test_password_reset_link_accepts_a_fresh_token(self):
        user = get_user_model().objects.create_user(
            username="valid-reset-user",
            email="valid-reset-user@example.com",
            password="Old-password-834!",
        )
        uid = urlsafe_base64_encode(str(user.pk).encode())
        token = default_token_generator.make_token(user)

        response = self.client.get(
            reverse(
                "password_reset_confirm",
                kwargs={"uidb64": uid, "token": token},
            )
        )

        self.assertRedirects(
            response,
            reverse(
                "password_reset_confirm",
                kwargs={"uidb64": uid, "token": "set-password"},
            ),
            fetch_redirect_response=False,
        )

        set_password_response = self.client.get(response["Location"])
        self.assertEqual(set_password_response.status_code, 200)
        self.assertContains(set_password_response, "Choose a new password")

    def test_password_reset_link_is_invalid_after_password_change(self):
        user = get_user_model().objects.create_user(
            username="used-reset-user",
            email="used-reset-user@example.com",
            password="Old-password-834!",
        )
        uid = urlsafe_base64_encode(str(user.pk).encode())
        token = default_token_generator.make_token(user)
        confirm_url = reverse(
            "password_reset_confirm",
            kwargs={"uidb64": uid, "token": token},
        )

        response = self.client.get(confirm_url)
        set_password_url = response["Location"]
        response = self.client.post(
            set_password_url,
            {
                "new_password1": "New-password-834!",
                "new_password2": "New-password-834!",
            },
        )

        self.assertRedirects(
            response,
            reverse("password_reset_complete"),
            fetch_redirect_response=False,
        )

        reused_response = self.client.get(confirm_url)
        self.assertContains(reused_response, "This link has expired")

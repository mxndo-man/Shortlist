"""The task pages (step 9): the Tasks tab, add, tick, edit, delete."""

from datetime import timedelta

from django.contrib.messages import get_messages
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import CustomUser

from .models import Application, Task
from .tests import make_posting

TASKS = reverse("tracker:tasks")
ADD = reverse("tracker:add_task")
TOGGLE = reverse("tracker:toggle_task")


def user(name):
    return CustomUser.objects.create_user(
        username=name, email=f"{name}@example.com", password="pass12345"
    )


class TaskTestCase(TestCase):
    def setUp(self):
        self.me = user("student")
        self.client.force_login(self.me)
        self.application = Application.objects.create(
            user=self.me, posting=make_posting(1)
        )

    def task(self, title="Ask for a reference", days=2, **fields):
        return Task.objects.create(
            user=self.me,
            title=title,
            due_at=timezone.now() + timedelta(days=days),
            **fields,
        )

    def messages(self, response):
        return [str(m) for m in get_messages(response.wsgi_request)]


class TasksTabTests(TaskTestCase):
    def test_open_soonest_first_then_done(self):
        self.task("Later", days=5)
        self.task("Sooner", days=1)
        self.task("Finished", days=1, done=True)
        response = self.client.get(TASKS)
        split = response.context["split"]
        self.assertEqual([t.title for t in split["open"]], ["Sooner", "Later"])
        self.assertEqual([t.title for t in split["done"]], ["Finished"])
        self.assertContains(response, "2 open tasks · 2 due this week")

    def test_empty_state(self):
        self.assertContains(self.client.get(TASKS), "Nothing to do.")

    def test_each_row_links_to_its_edit_page(self):
        task = self.task()
        self.assertContains(self.client.get(TASKS), f'href="{task.get_absolute_url()}"')

    def test_query_count_doesnt_grow_with_tasks(self):
        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(TASKS)
            return len(ctx)

        self.task(application=self.application)
        few = count()
        for n in range(4):
            self.task(f"T{n}", application=self.application)
        self.assertEqual(count(), few)


class AddTaskTests(TaskTestCase):
    def test_add_from_the_tasks_tab(self):
        response = self.client.post(
            ADD,
            {
                "title": " Write cover letter ",
                "due_at": "2026-12-04T09:00",
                "next": TASKS,
            },
        )
        self.assertRedirects(response, TASKS, fetch_redirect_response=False)
        task = Task.objects.get()
        self.assertEqual(
            (task.user, task.title, task.done), (self.me, "Write cover letter", False)
        )
        self.assertIsNone(task.application)
        local = timezone.localtime(task.due_at)
        self.assertEqual((local.month, local.day, local.hour), (12, 4, 9))

    def test_add_from_an_application_links_it(self):
        page = self.application.get_absolute_url()
        self.client.post(
            ADD,
            {
                "title": "Thank-you note",
                "due_at": "2026-12-04T09:00",
                "application": self.application.pk,
                "next": page,
            },
        )
        self.assertEqual(Task.objects.get().application, self.application)
        self.assertContains(self.client.get(page), "Thank-you note")

    def test_missing_title_or_bad_date_is_refused(self):
        response = self.client.post(ADD, {"title": "", "due_at": "2026-12-04T09:00"})
        self.assertIn("Title: This field is required.", self.messages(response))
        response = self.client.post(ADD, {"title": "x", "due_at": "someday"})
        self.assertTrue(any(m.startswith("Due:") for m in self.messages(response)))
        self.assertFalse(Task.objects.exists())

    def test_done_cant_be_set_when_adding(self):
        self.client.post(
            ADD, {"title": "x", "due_at": "2026-12-04T09:00", "done": "on"}
        )
        self.assertFalse(Task.objects.get().done)


class ToggleTaskTests(TaskTestCase):
    def test_tick_and_untick(self):
        task = self.task()
        self.client.post(TOGGLE, {"task": task.pk, "done": "1"})
        task.refresh_from_db()
        self.assertTrue(task.done)
        self.client.post(TOGGLE, {"task": task.pk, "done": "0"})
        task.refresh_from_db()
        self.assertFalse(task.done)

    def test_goes_back_where_it_came_from(self):
        task = self.task()
        response = self.client.post(
            TOGGLE, {"task": task.pk, "done": "1", "next": "/home/"}
        )
        self.assertRedirects(response, "/home/", fetch_redirect_response=False)

    def test_bad_requests(self):
        self.assertEqual(self.client.post(TOGGLE, {"done": "1"}).status_code, 400)
        self.assertEqual(
            self.client.post(TOGGLE, {"task": 999, "done": "1"}).status_code, 404
        )
        self.assertEqual(self.client.get(TOGGLE).status_code, 405)


class TaskDetailTests(TaskTestCase):
    def test_edit_everything(self):
        task = self.task()
        response = self.client.post(
            task.get_absolute_url(),
            {
                "title": "Ask Prof. Example for a letter",
                "due_at": "2026-12-10T17:00",
                "application": self.application.pk,
                "done": "on",
            },
        )
        self.assertRedirects(
            response, task.get_absolute_url(), fetch_redirect_response=False
        )
        task.refresh_from_db()
        self.assertEqual(task.title, "Ask Prof. Example for a letter")
        self.assertEqual(task.application, self.application)
        self.assertTrue(task.done)

    def test_unlink_from_an_application(self):
        task = self.task(application=self.application)
        self.client.post(
            task.get_absolute_url(),
            {"title": task.title, "due_at": "2026-12-10T17:00", "application": ""},
        )
        task.refresh_from_db()
        self.assertIsNone(task.application)

    def test_errors_are_shown_on_the_page(self):
        task = self.task()
        response = self.client.post(
            task.get_absolute_url(), {"title": "", "due_at": ""}
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This field is required.")

    def test_delete(self):
        task = self.task()
        response = self.client.post(reverse("tracker:delete_task", args=[task.pk]))
        self.assertRedirects(response, TASKS, fetch_redirect_response=False)
        self.assertFalse(Task.objects.exists())
        self.assertEqual(
            self.client.get(reverse("tracker:delete_task", args=[task.pk])).status_code,
            405,
        )

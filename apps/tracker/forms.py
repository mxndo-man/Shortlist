from datetime import datetime
from typing import ClassVar, cast

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import Application, Task


class LocalDateTimeField(forms.DateTimeField):
    """A date-time typed in the user's time zone, even in a daylight-saving changeover.

    When clocks go back, 1:30 AM happens twice, and Django refuses such a time as
    ambiguous ("couldn't be interpreted in time zone..."). Then a task saved at that time
    couldn't be saved again unchanged. Here such a time means its first occurrence
    (zoneinfo's default), and a time skipped when clocks go forward moves past the gap.
    """

    def to_python(self, value):
        try:
            return super().to_python(value)
        except ValidationError:
            try:
                naive = datetime.fromisoformat(str(value).strip())
            except ValueError:
                raise ValidationError(
                    self.error_messages["invalid"], code="invalid"
                ) from None
            if timezone.is_aware(naive):
                return naive
            return naive.replace(tzinfo=timezone.get_current_timezone())


class ApplicationForm(forms.ModelForm):
    """The application page's edit form. The posting can't change: an application is
    always for the posting it was started from."""

    class Meta:
        model = Application
        fields = ("status", "applied_on", "next_step_at", "notes")
        labels: ClassVar[dict] = {
            "applied_on": "Applied on",
            "next_step_at": "Next step",
            "notes": "Notes",
        }
        help_texts: ClassVar[dict] = {
            "next_step_at": "An interview or a call, for example. Shows on the card.",
            "notes": "Only you can see these.",
        }
        widgets: ClassVar[dict] = {
            # The browser's own date and date-time pickers.
            "applied_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "next_step_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            ),
            "notes": forms.Textarea(attrs={"rows": 6}),
        }
        field_classes: ClassVar[dict] = {"next_step_at": LocalDateTimeField}


class ApplicationChoiceField(forms.ModelChoiceField):
    """The "For application" menu: each option reads "Software Intern · Example Corp"."""

    def label_from_instance(self, obj):
        application = cast(Application, obj)
        return f"{application.posting.title} · {application.posting.organization}"


class TaskForm(forms.ModelForm):
    """Add or edit a task. The application list only offers the user's own applications,
    so a task can never be linked to someone else's (a forged id fails validation)."""

    class Meta:
        model = Task
        fields = ("title", "due_at", "application", "done")
        labels: ClassVar[dict] = {
            "due_at": "Due",
            "application": "For application",
            "done": "Done",
        }
        widgets: ClassVar[dict] = {
            "due_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            ),
        }
        field_classes: ClassVar[dict] = {
            "application": ApplicationChoiceField,
            "due_at": LocalDateTimeField,
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        field = cast(forms.ModelChoiceField, self.fields["application"])
        field.queryset = Application.objects.filter(user=user).select_related("posting")
        field.empty_label = "None"
        field.required = False
        self.fields["done"].required = False

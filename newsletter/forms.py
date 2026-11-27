from __future__ import annotations

from datetime import datetime
from typing import Any

from django import forms
from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm
from django.utils import timezone

from newsletter.models import Newsletter, Subscriber


class SubscribeForm(forms.Form):
    email = forms.EmailField(max_length=254, widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    name = forms.CharField(
        max_length=200, required=False, widget=forms.TextInput(attrs={"autocomplete": "name"})
    )
    # Honeypot: hidden from people, irresistible to naive bots.
    website = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off", "tabindex": "-1"}),
    )

    def clean_email(self) -> str:
        return str(self.cleaned_data["email"]).strip().lower()

    def clean_name(self) -> str:
        return " ".join(str(self.cleaned_data.get("name", "")).split())

    @property
    def is_bot(self) -> bool:
        return bool(self.cleaned_data.get("website"))


class StaffLoginForm(AuthenticationForm):
    username = forms.CharField(
        label="Email",
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "email", "autofocus": True}),
    )


class ImportForm(forms.Form):
    file = forms.FileField(label="CSV file", help_text="Columns: email (required), name (optional).")

    def clean_file(self) -> Any:
        upload = self.cleaned_data["file"]
        if upload.size > settings.IMPORT_MAX_BYTES:
            limit_mb = settings.IMPORT_MAX_BYTES / (1024 * 1024)
            raise forms.ValidationError(f"The file is larger than {limit_mb:.0f} MB.")
        if upload.size == 0:
            raise forms.ValidationError("The file is empty.")
        return upload


class NewsletterForm(forms.ModelForm[Newsletter]):
    class Meta:
        model = Newsletter
        fields = ["subject", "body_markdown"]
        labels = {"body_markdown": "Body (Markdown)"}
        widgets = {"body_markdown": forms.Textarea(attrs={"rows": 16})}

    def clean_subject(self) -> str:
        subject = " ".join(str(self.cleaned_data["subject"]).split())
        if not subject:
            raise forms.ValidationError("Enter a subject.")
        return subject

    def clean_body_markdown(self) -> str:
        body = str(self.cleaned_data["body_markdown"]).strip()
        if len(body) < 10:
            raise forms.ValidationError("Write at least a sentence (10 characters).")
        if len(body) > 200_000:
            raise forms.ValidationError("The body is too long (200,000 characters at most).")
        return body


class ScheduleForm(forms.Form):
    send_at = forms.DateTimeField(
        label="Send at",
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"],
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
    )

    def clean_send_at(self) -> datetime:
        value: datetime = self.cleaned_data["send_at"]
        if timezone.is_naive(value):
            value = timezone.make_aware(value)
        if value <= timezone.now():
            raise forms.ValidationError("Choose a time in the future.")
        return value


class SubscriberFilterForm(forms.Form):
    q = forms.CharField(required=False, max_length=200, label="Search")
    status = forms.ChoiceField(required=False, choices=[("", "Any status"), *Subscriber.Status.choices])
    source = forms.ChoiceField(required=False, choices=[("", "Any source"), *Subscriber.Source.choices])

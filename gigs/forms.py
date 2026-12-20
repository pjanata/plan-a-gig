from datetime import datetime
from zoneinfo import ZoneInfo, available_timezones

from django import forms
from django.contrib.auth import get_user_model
from django.utils import timezone

from catalog.models import Song
from gigs.models import Gig, Vote


class MemberChoiceField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, user):
        label = user.get_username()
        if user.get_full_name():
            label = f"{user.get_full_name()} ({label})"
        if not user.is_active:
            label += " (inactive)"
        return label


class GigForm(forms.ModelForm):
    voting_timezone = forms.ChoiceField(
        choices=[(name, name) for name in sorted(available_timezones())],
        initial="UTC",
        help_text="The voting cutoff is interpreted in this timezone.",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    voting_cutoff = forms.CharField(
        required=False,
        label="Voting cutoff",
        help_text="Voting opens when a cutoff is set. Changing the timezone reinterprets this local time.",
        widget=forms.DateTimeInput(attrs={"class": "form-control", "type": "datetime-local", "step": "any"}),
    )
    eligible_members = MemberChoiceField(
        queryset=get_user_model().objects.order_by("username", "pk"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Select the members eligible to vote. Inactive accounts cannot sign in.",
    )

    class Meta:
        model = Gig
        fields = ("name", "venue", "date", "voting_timezone", "voting_cutoff", "eligible_members")
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "venue": forms.TextInput(attrs={"class": "form-control"}),
            "date": forms.DateInput(attrs={"class": "form-control", "type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.voting_cutoff:
            local = timezone.localtime(self.instance.voting_cutoff, ZoneInfo(self.instance.voting_timezone))
            self.initial["voting_cutoff"] = local.replace(tzinfo=None).isoformat(timespec="microseconds" if local.microsecond else "seconds" if local.second else "minutes")

    def clean_voting_cutoff(self):
        value = self.cleaned_data["voting_cutoff"]
        if not value:
            return None
        try:
            local = datetime.fromisoformat(value)
        except ValueError:
            raise forms.ValidationError("Enter a valid local date and time.")
        if local.tzinfo is not None:
            raise forms.ValidationError("Enter a local date and time without an offset.")
        zone_name = self.cleaned_data.get("voting_timezone")
        if not zone_name:
            raise forms.ValidationError("Choose a valid timezone for the voting cutoff.")
        zone = ZoneInfo(zone_name)
        first = local.replace(tzinfo=zone, fold=0)
        second = local.replace(tzinfo=zone, fold=1)
        if first.utcoffset() != second.utcoffset():
            raise forms.ValidationError(
                "This local time is ambiguous or does not exist due to a clock change. Choose another time."
            )
        return first


class GigSongForm(forms.Form):
    songs = forms.ModelMultipleChoiceField(queryset=Song.objects.all(), required=False)
    revision = forms.CharField(widget=forms.HiddenInput)


class RatingForm(forms.Form):
    rating = forms.TypedChoiceField(choices=Vote.Rating.choices, coerce=int)

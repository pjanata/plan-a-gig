from django import forms
from django.contrib.auth import get_user_model

from catalog.models import Song
from gigs.models import Gig


class MemberChoiceField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, user):
        label = user.get_username()
        if user.get_full_name():
            label = f"{user.get_full_name()} ({label})"
        if not user.is_active:
            label += " (inactive)"
        return label


class GigForm(forms.ModelForm):
    eligible_members = MemberChoiceField(
        queryset=get_user_model().objects.order_by("username", "pk"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Select the members eligible to vote. Inactive accounts cannot sign in.",
    )

    class Meta:
        model = Gig
        fields = ("name", "venue", "date", "eligible_members")
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "venue": forms.TextInput(attrs={"class": "form-control"}),
            "date": forms.DateInput(attrs={"class": "form-control", "type": "date"}),
        }


class GigSongForm(forms.Form):
    songs = forms.ModelMultipleChoiceField(queryset=Song.objects.all(), required=False)
    revision = forms.CharField(widget=forms.HiddenInput)

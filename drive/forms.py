import re
from urllib.parse import urlsplit

from django import forms

FOLDER_PATH = re.compile(r"/(?:drive/(?:u/[0-9]+/)?)?folders/([A-Za-z0-9_-]+)/?")


class DiscoveryForm(forms.Form):
    folder_url = forms.URLField(
        label="Google Drive folder URL",
        max_length=2048,
        widget=forms.URLInput(
            attrs={
                "class": "form-control",
                "placeholder": "https://drive.google.com/drive/folders/...",
            }
        ),
    )

    def clean_folder_url(self):
        url = self.cleaned_data["folder_url"]
        parts = urlsplit(url)
        match = FOLDER_PATH.fullmatch(parts.path)
        if parts.scheme != "https" or parts.netloc.lower() != "drive.google.com" or not match:
            raise forms.ValidationError("Enter a Google Drive folder URL.")
        if len(match.group(1)) > 255:
            raise forms.ValidationError("The Google Drive folder ID is too long.")
        return match.group(1)

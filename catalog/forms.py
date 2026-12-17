from django import forms

from catalog.models import Song


class ReviewForm(forms.Form):
    action = forms.ChoiceField(choices=[("link", "Link to existing song(s)"), ("create", "Create a song"), ("defer", "Defer")])
    new_title = forms.CharField(max_length=512, required=False, label="New canonical title")
    song1 = forms.ModelChoiceField(queryset=Song.objects.none(), required=False, label="First song")
    song2 = forms.ModelChoiceField(queryset=Song.objects.none(), required=False, label="Second song (medley)")
    song3 = forms.ModelChoiceField(queryset=Song.objects.none(), required=False, label="Third song (medley)")
    additional_song_ids = forms.CharField(required=False, label="Additional song IDs in order (comma-separated)")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in ("song1", "song2", "song3"):
            self.fields[field].queryset = Song.objects.order_by("title", "pk")

    def clean(self):
        data = super().clean()
        songs = [data.get(key) for key in ("song1", "song2", "song3") if data.get(key)]
        raw_ids = data.get("additional_song_ids", "").strip()
        if raw_ids:
            parts = [part.strip() for part in raw_ids.split(",")]
            if any(not part.isdecimal() for part in parts):
                raise forms.ValidationError("Additional song IDs must be comma-separated numbers.")
            ids = [int(part) for part in parts]
            additional = {song.pk: song for song in Song.objects.filter(pk__in=ids)}
            if len(additional) != len(set(ids)):
                raise forms.ValidationError("An additional song ID does not exist.")
            songs.extend(additional[pk] for pk in ids)
        if data.get("action") == "link" and not songs:
            raise forms.ValidationError("Choose at least one song.")
        if data.get("action") == "create" and not data.get("new_title", "").strip():
            raise forms.ValidationError("Enter a canonical title.")
        if len({song.pk for song in songs}) != len(songs):
            raise forms.ValidationError("Choose different songs for each position.")
        data["songs"] = songs
        return data


class SongTitleForm(forms.Form):
    title = forms.CharField(max_length=512)


class AttachForm(forms.Form):
    song = forms.ModelChoiceField(queryset=Song.objects.none(), required=False)
    new_title = forms.CharField(max_length=512, required=False, label="Or create a canonical song")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["song"].queryset = Song.objects.order_by("title", "pk")

    def clean(self):
        data = super().clean()
        if bool(data.get("song")) == bool(data.get("new_title", "").strip()):
            raise forms.ValidationError("Choose an existing song or enter a new title, not both.")
        return data

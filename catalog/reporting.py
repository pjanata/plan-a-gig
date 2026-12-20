from collections import Counter, defaultdict

from django.db.models import Count
from django.urls import reverse

from catalog.models import Song, SongTrack


def catalog_data(organizer=False):
    years = defaultdict(Counter)
    rehearsals = SongTrack.objects.values_list(
        "song_id", "track__folder__rehearsal_id", "track__folder__rehearsal__date"
    ).distinct()
    for song_id, _, rehearsal_date in rehearsals:
        year = str(rehearsal_date.year) if rehearsal_date else "Unknown"
        years[song_id][year] += 1
    rows = []
    for song in Song.objects.annotate(source_count=Count("song_tracks")).order_by("title", "pk"):
        row = {
            "id": song.pk, "title": song.title, "sources": song.source_count,
            "rehearsals": sum(years[song.pk].values()), "years": dict(years[song.pk]),
            "song_url": reverse("song_page", args=[song.pk]),
        }
        if organizer:
            row["detail_url"] = reverse("song_detail", args=[song.pk])
            row["candidates_url"] = row["detail_url"] + "?candidates=1"
        rows.append(row)
    return rows

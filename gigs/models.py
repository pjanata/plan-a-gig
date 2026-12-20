from django.conf import settings
from django.db import models


class Gig(models.Model):
    name = models.CharField(max_length=200)
    venue = models.CharField(max_length=255, blank=True)
    date = models.DateField(null=True, blank=True)
    eligible_members = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="eligible_gigs"
    )
    candidate_songs = models.ManyToManyField(
        "catalog.Song", blank=True, related_name="candidate_gigs"
    )

    def __str__(self):
        return self.name

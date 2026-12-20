from django.conf import settings
from django.db import models


class Gig(models.Model):
    name = models.CharField(max_length=200)
    venue = models.CharField(max_length=255, blank=True)
    date = models.DateField(null=True, blank=True)
    voting_timezone = models.CharField(max_length=64, default="UTC")
    voting_cutoff = models.DateTimeField(null=True, blank=True)
    eligible_members = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="eligible_gigs"
    )
    candidate_songs = models.ManyToManyField(
        "catalog.Song", blank=True, related_name="candidate_gigs"
    )

    def __str__(self):
        return self.name


class Vote(models.Model):
    class Rating(models.IntegerChoices):
        STRONGLY_AGAINST = 0, "Strongly against"
        RATHER_NOT = 1, "Would rather not"
        NEUTRAL = 2, "Okay if we do, okay if we don't"
        LETS_PLAY = 3, "Sure, let's play it"
        STRONGLY_FOR = 4, "Have to do this one!"

    gig = models.ForeignKey(Gig, on_delete=models.CASCADE, related_name="votes")
    member = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    song = models.ForeignKey("catalog.Song", on_delete=models.PROTECT)
    rating = models.PositiveSmallIntegerField(choices=Rating.choices)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["gig", "member", "song"], name="one_vote_per_gig_member_song"),
            models.CheckConstraint(condition=models.Q(rating__gte=0, rating__lte=4), name="vote_rating_range"),
        ]


class BallotLock(models.Model):
    gig = models.ForeignKey(Gig, on_delete=models.CASCADE, related_name="ballot_locks")
    member = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    locked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["gig", "member"], name="one_ballot_lock_per_gig_member"),
        ]

from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path

from catalog import views as catalog_views
from drive import views as drive_views
from gigs import views as gigs_views
from gigs import voting_views
from members import views
from members import google_auth
from members.forms import LoginForm

urlpatterns = [
    path("admin/", admin.site.urls),
    path(
        "accounts/login/",
        auth_views.LoginView.as_view(authentication_form=LoginForm),
        name="login",
    ),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("accounts/activate/", google_auth.activate, name="member_activate"),
    path("accounts/activate/google/", google_auth.google_activate, name="google_activate"),
    path("accounts/google/connect/", google_auth.google_connect, name="google_connect"),
    path("accounts/google/start/", google_auth.google_start, name="google_start"),
    path("accounts/google/callback/", google_auth.google_callback, name="google_callback"),
    path("", views.home, name="home"),
    path("catalog/", views.catalog_home, name="catalog_home"),
    path("organizer/catalog/", views.catalog_home, name="organizer_catalog"),
    path("organizer/members/", views.member_list, name="member_list"),
    path("organizer/members/new/", views.member_create, name="member_create"),
    path("organizer/members/<int:pk>/", views.member_detail, name="member_detail"),
    path("organizer/members/<int:pk>/deactivate/", views.member_deactivate, name="member_deactivate"),
    path("organizer/members/<int:pk>/reactivate/", views.member_reactivate, name="member_reactivate"),
    path("organizer/members/<int:pk>/invitation/", views.member_invitation, name="member_invitation"),
    path("organizer/gigs/", gigs_views.gig_list, name="gig_list"),
    path("organizer/gigs/new/", gigs_views.gig_create, name="gig_create"),
    path("organizer/gigs/<int:pk>/", gigs_views.gig_edit, name="gig_edit"),
    path("organizer/gigs/<int:pk>/songs/", gigs_views.gig_songs, name="gig_songs"),
    path("organizer/gigs/<int:pk>/voting-status/", voting_views.voting_status, name="gig_voting_status"),
    path("organizer/gigs/<int:pk>/members/<int:member_id>/unlock/", voting_views.unlock_ballot, name="gig_unlock_ballot"),
    path("gigs/<int:pk>/vote/", voting_views.ballot, name="gig_ballot"),
    path("gigs/<int:pk>/results/", voting_views.results, name="gig_results"),
    path("gigs/<int:pk>/vote/lock/", voting_views.lock_ballot, name="gig_lock_ballot"),
    path("gigs/<int:pk>/vote/bulk/review/", voting_views.bulk_review, name="gig_bulk_review"),
    path("gigs/<int:pk>/vote/bulk/confirm/", voting_views.bulk_confirm, name="gig_bulk_confirm"),
    path("organizer/discovery/", drive_views.discovery_index, name="discovery_index"),
    path(
        "organizer/discovery/<uuid:job_id>/",
        drive_views.discovery_detail,
        name="discovery_detail",
    ),
    path("organizer/discovery/<uuid:job_id>/stage/", catalog_views.stage, name="import_stage"),
    path("organizer/import/<uuid:batch_id>/", catalog_views.import_detail, name="import_detail"),
    path("organizer/import/<uuid:batch_id>/review/<int:group_id>/", catalog_views.review_group, name="review_group"),
    path("organizer/import/<uuid:batch_id>/split/<int:track_id>/", catalog_views.split_track, name="split_track"),
    path("organizer/import/<uuid:batch_id>/defer/", catalog_views.defer_unreviewed, name="defer_unreviewed"),
    path("organizer/import/<uuid:batch_id>/restore/", catalog_views.restore_review, name="restore_review"),
    path("organizer/import/<uuid:batch_id>/commit/", catalog_views.commit, name="import_commit"),
    path("songs/", catalog_views.song_list, name="song_list"),
    path("organizer/songs/", catalog_views.song_list, name="organizer_song_list"),
    path("organizer/songs/candidates/", catalog_views.song_candidates, name="song_candidates"),
    path("songs/frequency/", catalog_views.song_frequency, name="song_frequency"),
    path("songs/<int:song_id>/", catalog_views.song_page, name="song_page"),
    path("organizer/songs/<int:song_id>/", catalog_views.song_detail, name="song_detail"),
    path("organizer/songs/<int:song_id>/delete/", catalog_views.song_delete, name="song_delete"),
    path("organizer/songs/<int:song_id>/detach/<int:track_id>/", catalog_views.detach, name="song_detach"),
    path("orphans/", catalog_views.orphan_list, name="orphan_list"),
    path("organizer/orphans/", catalog_views.orphan_list, name="organizer_orphan_list"),
    path("organizer/orphans/<int:track_id>/", catalog_views.attach, name="orphan_attach"),
]

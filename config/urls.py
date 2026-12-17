from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path

from drive import views as drive_views
from members import views
from members.forms import LoginForm

urlpatterns = [
    path("admin/", admin.site.urls),
    path(
        "accounts/login/",
        auth_views.LoginView.as_view(authentication_form=LoginForm),
        name="login",
    ),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", views.home, name="home"),
    path("organizer/", views.organizer_home, name="organizer_home"),
    path("organizer/discovery/", drive_views.discovery_index, name="discovery_index"),
    path(
        "organizer/discovery/<uuid:job_id>/",
        drive_views.discovery_detail,
        name="discovery_detail",
    ),
]

"""URL configuration for apps.accounts."""

from django.urls import path

from .views import AuthCsrfView, AuthLoginView, AuthLogoutView, AuthMeView

app_name = "accounts"

urlpatterns = [
    path("auth/csrf/", AuthCsrfView.as_view(), name="csrf"),
    path("auth/login/", AuthLoginView.as_view(), name="login"),
    path("auth/logout/", AuthLogoutView.as_view(), name="logout"),
    path("auth/me/", AuthMeView.as_view(), name="me"),
]

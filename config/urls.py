from django.urls import include, path

from accounts import views

urlpatterns = [
    path("", views.home, name="home"),
    path("workspace/", views.workspace, name="workspace"),
    path("settings/", views.settings_view, name="settings"),
    path("settings/delete/", views.delete_account, name="account_delete"),
    path("accounts/", include("allauth.urls")),
]

handler400 = "accounts.views.bad_request"
handler403 = "accounts.views.permission_denied"
handler404 = "accounts.views.not_found"
handler500 = "accounts.views.server_error"

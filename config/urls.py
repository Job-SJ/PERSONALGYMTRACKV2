from django.urls import include, path

from accounts import views
from fitness import views as fitness
from fitness.coach import coach

urlpatterns = [
    path("", views.home, name="home"),
    path("workspace/", fitness.overview, name="workspace"),
    path("hevy/", fitness.hevy, name="hevy"),
    path("calories/", fitness.calories, name="calories"),
    path("progress/", fitness.progress, name="progress"),
    path("coach/", coach, name="coach"),
    path("coach/<int:pk>/", coach, name="conversation"),
    path("settings/", fitness.settings_view, name="settings"),
    path("settings/export/", fitness.export, name="fitness_export"),
    path("settings/delete/", views.delete_account, name="account_delete"),
    path("accounts/", include("allauth.urls")),
]

handler400 = "accounts.views.bad_request"
handler403 = "accounts.views.permission_denied"
handler404 = "accounts.views.not_found"
handler500 = "accounts.views.server_error"

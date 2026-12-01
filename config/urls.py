from django.contrib import admin
from django.urls import include, path

from accounts import views as account_views
from warehouse import views as wh

api = [
    # Auth
    path("auth/login/", account_views.LoginView.as_view()),
    path("auth/logout/", account_views.LogoutView.as_view()),
    path("auth/me/", account_views.MeView.as_view()),
    # User administration (admin only)
    path("users/", account_views.UserListCreateView.as_view()),
    path("users/<int:pk>/", account_views.UserDetailView.as_view()),
    path("users/<int:pk>/set-password/", account_views.UserSetPasswordView.as_view()),
    # Warehouse (read: all roles)
    path("warehouse/map/", wh.WarehouseMapView.as_view()),
    path("pallets/", wh.PalletListView.as_view()),
    path("pallets/<int:pk>/", wh.PalletDetailView.as_view()),
    path("movements/", wh.MovementListView.as_view()),
    path("shuttle/", wh.ShuttleView.as_view()),
    # Stock operations (technician/admin)
    path("operations/load/", wh.LoadView.as_view()),
    path("operations/unload/", wh.UnloadView.as_view()),
    # Auditor dashboard (auditor/admin)
    path("dashboard/", wh.DashboardView.as_view()),
]

urlpatterns = [
    path("", wh.health),
    path("health/", wh.health),
    path("api/", include(api)),
    path("django-admin/", admin.site.urls),
]

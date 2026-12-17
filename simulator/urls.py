from django.urls import path

from . import views

urlpatterns = [
    path("scenarios/", views.ScenarioListView.as_view(), name="scenario-list"),
    path("scenarios/<slug:scenario_id>/", views.ScenarioDetailView.as_view(), name="scenario-detail"),
    path("scenarios/<slug:scenario_id>/ascan/", views.AScanView.as_view(), name="scenario-ascan"),
]

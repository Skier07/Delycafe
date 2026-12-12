from django.urls import path

from .views import OpenView, PreferencesView

urlpatterns = [
    path('preferences/', PreferencesView.as_view()),
    path('opened/', OpenView.as_view()),
]

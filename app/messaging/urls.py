from django.urls import path

from . import views

app_name = "messaging"

urlpatterns = [
    path("", views.inbox, name="inbox"),
    path("<int:pk>/", views.conversation, name="conversation"),
    path("<int:pk>/bloquer/", views.block, name="block"),
    path("<int:pk>/archiver/", views.archive, name="archive"),
    path("ecrire/<str:kind>/<int:pk>/", views.start, name="start"),
    path("message/<int:pk>/supprimer/", views.delete_message, name="delete-message"),
]

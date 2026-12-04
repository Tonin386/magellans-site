from django.urls import path

from . import views

app_name = "noticeboard"

urlpatterns = [
    path("", views.board_list, name="list"),
    path("nouvelle/", views.post_create, name="create"),
    path("mes-annonces/", views.my_posts, name="mine"),
    path("<int:pk>/", views.post_detail, name="detail"),
    path("<int:pk>/modifier/", views.post_edit, name="edit"),
    path("<int:pk>/repondre/", views.reply_create, name="reply"),
    path("<int:pk>/statut/<str:action>/", views.post_action, name="action"),
    path("reponses/<int:pk>/supprimer/", views.reply_delete, name="reply-delete"),
    path("gerer/<str:key>/", views.manage, name="manage"),
    path("signaler/<str:kind>/<int:pk>/", views.report, name="report"),
]

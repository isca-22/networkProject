from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="index"),
    path("following", views.following, name="following"),
    path("profile/<str:username>", views.profile, name="profile"),
    path("login", views.login_view, name="login"),
    path("logout", views.logout_view, name="logout"),
    path("register", views.register, name="register"),
    path("api/posts", views.create_post, name="api_create_post"),
    path("api/posts/<int:post_id>", views.edit_post, name="api_edit_post"),
    path("api/posts/<int:post_id>/like", views.like_post, name="api_like_post"),
    path(
        "api/users/<str:username>/follow",
        views.follow_user,
        name="api_follow_user",
    ),
]

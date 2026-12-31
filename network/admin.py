from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import Follow, Like, Post, User


@admin.register(User)
class NetworkUserAdmin(UserAdmin):
    pass


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    list_display = ("id", "author", "created_at", "updated_at", "content_preview")
    list_select_related = ("author",)
    search_fields = ("author__username", "content")
    list_filter = ("created_at",)
    readonly_fields = ("created_at", "updated_at")

    @admin.display(description="Content")
    def content_preview(self, obj):
        return obj.content[:60] + ("…" if len(obj.content) > 60 else "")


@admin.register(Like)
class LikeAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "post", "created_at")
    list_select_related = ("user", "post", "post__author")
    search_fields = ("user__username", "post__content")


@admin.register(Follow)
class FollowAdmin(admin.ModelAdmin):
    list_display = ("id", "follower", "following", "created_at")
    list_select_related = ("follower", "following")
    search_fields = ("follower__username", "following__username")

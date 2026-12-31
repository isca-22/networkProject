import json
from functools import wraps

from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import BooleanField, Count, Exists, OuterRef, Subquery, Value
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.http import url_has_allowed_host_and_scheme

from .models import Follow, Like, Post, User

POSTS_PER_PAGE = 10


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _posts_for(user):
    """Return posts with like count and the current user's like state."""
    queryset = Post.objects.select_related("author").annotate(
        like_count=Count("likes")
    )
    if user.is_authenticated:
        queryset = queryset.annotate(
            liked_by_me=Exists(
                Like.objects.filter(post_id=OuterRef("pk"), user_id=user.pk)
            )
        )
    else:
        queryset = queryset.annotate(
            liked_by_me=Value(False, output_field=BooleanField())
        )
    # GROUP BY (from the annotation above) drops Meta.ordering, so make the
    # newest-first order explicit for both pagination and stable tie-breaking.
    return queryset.order_by("-created_at", "-id")


def _serialize_post(post, user):
    like_count = getattr(post, "like_count", None)
    if like_count is None:
        like_count = post.likes.count()

    liked_by_me = getattr(post, "liked_by_me", None)
    if liked_by_me is None:
        liked_by_me = user.is_authenticated and Like.objects.filter(
            post_id=post.pk, user_id=user.pk
        ).exists()

    return {
        "id": post.pk,
        "author": post.author.username,
        "author_url": reverse("profile", args=[post.author.username]),
        "content": post.content,
        "created_at": post.created_at.isoformat(),
        "created_at_display": date_format(
            timezone.localtime(post.created_at), "M j, Y, g:i a"
        ),
        "edited": post.was_edited,
        "like_count": like_count,
        "liked_by_me": bool(liked_by_me),
        "can_edit": bool(user.is_authenticated and post.author_id == user.pk),
        "like_url": reverse("api_like_post", args=[post.pk]),
        "edit_url": reverse("api_edit_post", args=[post.pk]),
    }


def _get_page(request, queryset):
    """Paginate a queryset, gracefully clamping invalid page numbers."""
    paginator = Paginator(queryset, POSTS_PER_PAGE)
    raw_page = request.GET.get("page", "1")
    try:
        number = int(raw_page)
    except (TypeError, ValueError):
        number = 1

    if number < 1:
        number = 1
    elif number > paginator.num_pages:
        number = paginator.num_pages

    return paginator.page(number)


def _safe_next_url(request):
    next_url = request.POST.get("next") or request.GET.get("next") or ""
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return next_url
    return ""


def _api_error(message, status):
    return JsonResponse({"error": message}, status=status)


def _read_json(request):
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _validated_content(data):
    content = data.get("content")
    if not isinstance(content, str):
        return None, "Post content must be a string."
    content = content.strip()
    if not content:
        return None, "Post content cannot be empty."
    return content, None


def api_login_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return _api_error("Authentication required.", 401)
        return view(request, *args, **kwargs)

    return wrapper


def api_methods(*allowed_methods):
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method not in allowed_methods:
                response = _api_error(
                    f"Method {request.method} not allowed.", 405
                )
                response["Allow"] = ", ".join(allowed_methods)
                return response
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


def index(request):
    page_obj = _get_page(request, _posts_for(request.user))
    return render(
        request,
        "network/index.html",
        {
            "page_obj": page_obj,
            "posts": page_obj.object_list,
        },
    )


@login_required
def following(request):
    followed_authors = Follow.objects.filter(follower=request.user).values(
        "following_id"
    )
    queryset = _posts_for(request.user).filter(
        author_id__in=Subquery(followed_authors)
    )
    page_obj = _get_page(request, queryset)
    return render(
        request,
        "network/following.html",
        {
            "page_obj": page_obj,
            "posts": page_obj.object_list,
            "followed_count": followed_authors.count(),
        },
    )


def profile(request, username):
    profile_user = get_object_or_404(User, username=username)
    is_own_profile = bool(
        request.user.is_authenticated and request.user.pk == profile_user.pk
    )

    is_following = False
    if request.user.is_authenticated and not is_own_profile:
        is_following = Follow.objects.filter(
            follower=request.user, following=profile_user
        ).exists()

    posts = _posts_for(request.user).filter(author=profile_user)
    followers_count = Follow.objects.filter(following=profile_user).count()
    following_count = Follow.objects.filter(follower=profile_user).count()

    return render(
        request,
        "network/profile.html",
        {
            "profile_user": profile_user,
            "posts": posts,
            "followers_count": followers_count,
            "following_count": following_count,
            "is_following": is_following,
            "is_own_profile": is_own_profile,
        },
    )


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


def login_view(request):
    next_url = _safe_next_url(request)

    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        user = authenticate(request, username=username, password=password)

        if user is not None:
            login(request, user)
            return redirect(next_url or "index")

        return render(
            request,
            "network/login.html",
            {
                "message": "Invalid username and/or password.",
                "username": username,
                "next": next_url,
            },
        )

    return render(request, "network/login.html", {"next": next_url})


def logout_view(request):
    logout(request)
    return redirect("index")


def register(request):
    next_url = _safe_next_url(request)

    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        email = request.POST.get("email", "").strip()
        password = request.POST.get("password", "")
        confirmation = request.POST.get("confirmation", "")

        message = None
        if not username:
            message = "Username is required."
        elif not password:
            message = "Password is required."
        elif password != confirmation:
            message = "Passwords must match."
        elif User.objects.filter(username__iexact=username).exists():
            message = "Username already taken."
        else:
            try:
                user = User.objects.create_user(
                    username=username,
                    email=email,
                    password=password,
                )
            except IntegrityError:
                message = "Username already taken."
            else:
                login(request, user)
                return redirect(next_url or "index")

        return render(
            request,
            "network/register.html",
            {
                "message": message,
                "username": username,
                "email": email,
                "next": next_url,
            },
        )

    return render(request, "network/register.html", {"next": next_url})


# ---------------------------------------------------------------------------
# JSON API
# ---------------------------------------------------------------------------


@api_methods("POST")
@api_login_required
def create_post(request):
    data = _read_json(request)
    if data is None:
        return _api_error("Invalid JSON body.", 400)

    content, error = _validated_content(data)
    if error:
        return _api_error(error, 400)

    post = Post.objects.create(author=request.user, content=content)
    post = _posts_for(request.user).get(pk=post.pk)
    return JsonResponse({"post": _serialize_post(post, request.user)}, status=201)


@api_methods("PUT", "PATCH")
@api_login_required
def edit_post(request, post_id):
    post = Post.objects.filter(pk=post_id).first()
    if post is None:
        return _api_error("Post not found.", 404)
    if post.author_id != request.user.pk:
        return _api_error("You can only edit your own posts.", 403)

    data = _read_json(request)
    if data is None:
        return _api_error("Invalid JSON body.", 400)

    content, error = _validated_content(data)
    if error:
        return _api_error(error, 400)

    post.content = content
    post.is_edited = True
    post.save(update_fields=["content", "is_edited", "updated_at"])
    post = _posts_for(request.user).get(pk=post.pk)
    return JsonResponse({"post": _serialize_post(post, request.user)})


@api_methods("POST", "DELETE")
@api_login_required
def like_post(request, post_id):
    post = Post.objects.filter(pk=post_id).first()
    if post is None:
        return _api_error("Post not found.", 404)

    if request.method == "POST":
        Like.objects.get_or_create(user=request.user, post=post)
    else:
        Like.objects.filter(user=request.user, post=post).delete()

    liked = Like.objects.filter(user=request.user, post=post).exists()
    like_count = Like.objects.filter(post=post).count()
    return JsonResponse({"liked": liked, "like_count": like_count})


@api_methods("POST", "DELETE")
@api_login_required
def follow_user(request, username):
    target = User.objects.filter(username=username).first()
    if target is None:
        return _api_error("User not found.", 404)
    if target.pk == request.user.pk:
        return _api_error("You cannot follow yourself.", 400)

    if request.method == "POST":
        Follow.objects.get_or_create(follower=request.user, following=target)
    else:
        Follow.objects.filter(follower=request.user, following=target).delete()

    is_following = Follow.objects.filter(
        follower=request.user, following=target
    ).exists()
    followers_count = Follow.objects.filter(following=target).count()
    return JsonResponse(
        {"following": is_following, "followers_count": followers_count}
    )

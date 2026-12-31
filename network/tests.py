import json
import re
from datetime import timedelta
from io import StringIO

from django.contrib.auth import authenticate
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Follow, Like, Post, User


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"]
)
class FastPasswordTestCase(TestCase):
    """Use a fast password hasher so the suite stays quick."""


class NetworkTestCase(FastPasswordTestCase):
    def setUp(self):
        self.alice = User.objects.create_user(
            username="alice", email="alice@example.com", password="password123"
        )
        self.bob = User.objects.create_user(
            username="bob", email="bob@example.com", password="password123"
        )
        self.carol = User.objects.create_user(
            username="carol", email="carol@example.com", password="password123"
        )

    def make_post(self, author, content, minutes_ago=None):
        post = Post.objects.create(author=author, content=content)
        if minutes_ago is not None:
            stamp = timezone.now() - timedelta(minutes=minutes_ago)
            Post.objects.filter(pk=post.pk).update(
                created_at=stamp, updated_at=stamp
            )
            post.refresh_from_db()
        return post

    def post_json(self, url, payload, method="post"):
        client_method = getattr(self.client, method)
        return client_method(
            url,
            data=json.dumps(payload),
            content_type="application/json",
        )


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class ModelTests(NetworkTestCase):
    def test_like_is_unique_per_user_and_post(self):
        post = self.make_post(self.alice, "Hello")
        Like.objects.create(user=self.bob, post=post)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Like.objects.create(user=self.bob, post=post)

        self.assertEqual(Like.objects.filter(post=post).count(), 1)

    def test_different_users_can_like_the_same_post(self):
        post = self.make_post(self.alice, "Hello")
        Like.objects.create(user=self.alice, post=post)
        Like.objects.create(user=self.bob, post=post)
        self.assertEqual(post.likes.count(), 2)

    def test_follow_is_unique_per_pair(self):
        Follow.objects.create(follower=self.alice, following=self.bob)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Follow.objects.create(follower=self.alice, following=self.bob)

        self.assertEqual(Follow.objects.count(), 1)

    def test_self_follow_is_rejected_by_database_constraint(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Follow.objects.create(follower=self.alice, following=self.alice)

        self.assertEqual(Follow.objects.count(), 0)

    def test_post_default_ordering_is_newest_first(self):
        older = self.make_post(self.alice, "Older", minutes_ago=20)
        newer = self.make_post(self.bob, "Newer", minutes_ago=5)
        self.assertEqual(list(Post.objects.all()), [newer, older])

    def test_was_edited_reflects_is_edited_flag(self):
        post = self.make_post(self.alice, "Original")
        self.assertFalse(post.was_edited)
        post.is_edited = True
        post.save(update_fields=["is_edited"])
        post.refresh_from_db()
        self.assertTrue(post.was_edited)


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


class IndexPageTests(NetworkTestCase):
    def test_index_shows_posts_newest_first_with_metadata(self):
        older = self.make_post(self.alice, "Older post", minutes_ago=30)
        newer = self.make_post(self.bob, "Newer post", minutes_ago=5)
        Like.objects.create(user=self.alice, post=newer)
        Like.objects.create(user=self.carol, post=newer)

        response = self.client.get(reverse("index"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [post.pk for post in response.context["posts"]],
            [newer.pk, older.pk],
        )
        html = response.content.decode()
        self.assertIn("Newer post", html)
        self.assertIn("Older post", html)
        self.assertIn('class="like-count">2</span>', html)
        self.assertLess(html.index("Newer post"), html.index("Older post"))

    def test_index_anonymous_gets_guest_banner_and_no_composer(self):
        self.make_post(self.alice, "A post")

        response = self.client.get(reverse("index"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Join the conversation")
        self.assertNotContains(response, 'id="new-post-form"')
        self.assertContains(response, 'title="Log in to like posts"')
        self.assertNotContains(response, "edit-button")

    def test_index_authenticated_gets_composer_and_edit_only_for_own_posts(self):
        alice_post = self.make_post(self.alice, "Alice post")
        bob_post = self.make_post(self.bob, "Bob post")
        self.client.force_login(self.alice)

        response = self.client.get(reverse("index"))

        self.assertContains(response, 'id="new-post-form"')
        self.assertContains(response, "New Post")
        html = response.content.decode()

        alice_card = html.split(f'data-post-id="{alice_post.pk}"', 1)[1].split(
            "</article>", 1
        )[0]
        bob_card = html.split(f'data-post-id="{bob_post.pk}"', 1)[1].split(
            "</article>", 1
        )[0]

        self.assertIn("edit-button", alice_card)
        self.assertNotIn("edit-button", bob_card)
        self.assertNotIn("disabled title", alice_card)

    def test_index_shows_empty_state_when_there_are_no_posts(self):
        response = self.client.get(reverse("index"))
        self.assertContains(response, "No posts yet")
        self.assertContains(response, 'id="empty-state"')

    def test_post_content_is_escaped_in_html(self):
        self.make_post(self.alice, "<script>alert('xss')</script>")

        response = self.client.get(reverse("index"))

        self.assertNotContains(response, "<script>alert('xss')</script>")
        self.assertContains(response, "&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;")

    def test_index_query_count_stays_small_for_auth_user(self):
        self.make_post(self.alice, "First")
        self.make_post(self.bob, "Second")
        self.client.force_login(self.alice)

        # Session, user, posts (+ authors), like counts, and like state should
        # not grow with the number of posts.
        with self.assertNumQueries(4):
            response = self.client.get(reverse("index"))
        self.assertEqual(response.status_code, 200)


class FollowingPageTests(NetworkTestCase):
    def test_following_requires_login(self):
        response = self.client.get(reverse("following"))
        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('following')}",
            fetch_redirect_response=False,
        )

    def test_following_shows_only_posts_of_followed_users(self):
        Follow.objects.create(follower=self.alice, following=self.bob)
        self.make_post(self.alice, "Alice post", minutes_ago=30)
        bob_post = self.make_post(self.bob, "Bob post", minutes_ago=20)
        self.make_post(self.carol, "Carol post", minutes_ago=10)
        bob_newer = self.make_post(self.bob, "Bob newer", minutes_ago=5)
        self.client.force_login(self.alice)

        response = self.client.get(reverse("following"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [post.pk for post in response.context["posts"]],
            [bob_newer.pk, bob_post.pk],
        )
        self.assertContains(response, "Bob newer")
        self.assertContains(response, "Bob post")
        self.assertNotContains(response, "Alice post")
        self.assertNotContains(response, "Carol post")

    def test_following_empty_state_when_following_nobody(self):
        self.client.force_login(self.alice)

        response = self.client.get(reverse("following"))

        self.assertContains(response, "Your feed is waiting")
        self.assertContains(response, reverse("index"))

    def test_following_empty_state_when_followed_users_have_no_posts(self):
        Follow.objects.create(follower=self.alice, following=self.bob)
        self.client.force_login(self.alice)

        response = self.client.get(reverse("following"))

        self.assertContains(response, "Nothing here yet")
        self.assertEqual(list(response.context["posts"]), [])


class ProfilePageTests(NetworkTestCase):
    def setUp(self):
        super().setUp()
        Follow.objects.create(follower=self.alice, following=self.bob)
        Follow.objects.create(follower=self.carol, following=self.bob)
        Follow.objects.create(follower=self.bob, following=self.carol)

    def test_profile_anonymous_shows_counts_and_posts_without_follow_button(self):
        bob_post = self.make_post(self.bob, "Thoughts from Bob")

        response = self.client.get(reverse("profile", args=["bob"]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["followers_count"], 2)
        self.assertEqual(response.context["following_count"], 1)
        self.assertFalse(response.context["is_following"])
        self.assertFalse(response.context["is_own_profile"])
        self.assertEqual(list(response.context["posts"]), [bob_post])
        self.assertContains(response, '<dd id="followers-count">2</dd>', html=True)
        self.assertContains(response, '<dd id="following-count">1</dd>', html=True)
        self.assertContains(response, '<dd id="posts-count">1</dd>', html=True)
        self.assertContains(response, "Thoughts from Bob")
        self.assertNotContains(response, "follow-button")
        self.assertContains(response, "Log in to follow")
        self.assertNotContains(response, "edit-button")

    def test_profile_logged_in_other_user_sees_follow_or_unfollow(self):
        self.client.force_login(self.alice)

        following_response = self.client.get(reverse("profile", args=["bob"]))
        self.assertTrue(following_response.context["is_following"])
        self.assertContains(following_response, "follow-button is-following")
        self.assertContains(following_response, "Unfollow")
        self.assertContains(following_response, 'aria-pressed="true"')

        not_following_response = self.client.get(reverse("profile", args=["carol"]))
        self.assertFalse(not_following_response.context["is_following"])
        self.assertContains(not_following_response, "follow-button")
        self.assertNotContains(not_following_response, "is-following")
        self.assertContains(not_following_response, 'aria-pressed="false"')
        self.assertNotContains(not_following_response, "Unfollow")

    def test_own_profile_hides_follow_button(self):
        own_post = self.make_post(self.bob, "Hello from Bob")
        self.client.force_login(self.bob)

        response = self.client.get(reverse("profile", args=["bob"]))

        self.assertTrue(response.context["is_own_profile"])
        self.assertFalse(response.context["is_following"])
        self.assertNotContains(response, "follow-button")
        self.assertContains(response, "Your profile")
        self.assertContains(response, "This is you")
        self.assertContains(response, "edit-button")
        self.assertEqual(list(response.context["posts"]), [own_post])

    def test_profile_shows_all_posts_without_paginating(self):
        for index in range(12):
            self.make_post(self.bob, f"Bob post {index}", minutes_ago=100 - index)

        response = self.client.get(reverse("profile", args=["bob"]))

        self.assertEqual(len(response.context["posts"]), 12)
        self.assertEqual(
            response.content.decode().count('class="post-card card"'), 12
        )

    def test_unknown_profile_returns_404(self):
        response = self.client.get(reverse("profile", args=["nobody"]))
        self.assertEqual(response.status_code, 404)


class PaginationTests(NetworkTestCase):
    def create_index_posts(self, count=15):
        for index in range(count):
            self.make_post(
                self.alice,
                f"Post {index:02d}",
                minutes_ago=count - index,
            )

    def test_index_paginates_ten_posts_per_page_in_stable_order(self):
        self.create_index_posts(15)
        expected_ids = list(
            Post.objects.order_by("-created_at", "-id").values_list("id", flat=True)
        )
        self.assertEqual(len(expected_ids), 15)

        first_response = self.client.get(reverse("index"))
        first_page = first_response.context["page_obj"]
        self.assertEqual(first_page.number, 1)
        self.assertEqual(first_page.paginator.num_pages, 2)
        self.assertEqual(first_page.paginator.count, 15)
        self.assertEqual(len(first_response.context["posts"]), 10)
        self.assertTrue(first_page.has_next())
        self.assertFalse(first_page.has_previous())
        self.assertEqual(
            [post.pk for post in first_response.context["posts"]],
            expected_ids[:10],
        )
        self.assertContains(first_response, 'href="?page=2"')
        self.assertContains(first_response, "Page 1 of 2")
        self.assertContains(first_response, "pagination-link disabled")

        second_response = self.client.get(reverse("index"), {"page": 2})
        second_page = second_response.context["page_obj"]
        self.assertEqual(second_page.number, 2)
        self.assertEqual(len(second_response.context["posts"]), 5)
        self.assertFalse(second_page.has_next())
        self.assertTrue(second_page.has_previous())
        self.assertEqual(
            [post.pk for post in second_response.context["posts"]],
            expected_ids[10:],
        )
        self.assertContains(second_response, 'href="?page=1"')
        self.assertContains(second_response, "Page 2 of 2")

        all_rendered = [
            post.pk for post in first_response.context["posts"]
        ] + [post.pk for post in second_response.context["posts"]]
        self.assertEqual(all_rendered, expected_ids)
        self.assertEqual(len(set(all_rendered)), 15)

    def test_exactly_ten_posts_has_no_pagination_controls(self):
        self.create_index_posts(10)

        response = self.client.get(reverse("index"))

        self.assertEqual(response.context["page_obj"].paginator.num_pages, 1)
        self.assertNotContains(response, "pagination-link")

    def test_out_of_range_and_invalid_pages_are_clamped(self):
        self.create_index_posts(15)

        cases = [
            ("abc", 1),
            ("2.5", 1),
            ("0", 1),
            ("-3", 1),
            ("999", 2),
            ("2", 2),
        ]
        for raw_page, expected_number in cases:
            with self.subTest(page=raw_page):
                response = self.client.get(reverse("index"), {"page": raw_page})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["page_obj"].number, expected_number)

    def test_following_paginates_ten_posts_per_page(self):
        Follow.objects.create(follower=self.alice, following=self.bob)
        Follow.objects.create(follower=self.alice, following=self.carol)
        authors = [self.bob, self.carol, self.alice]
        for index in range(17):
            self.make_post(
                authors[index % 3],
                f"Feed post {index:02d}",
                minutes_ago=100 - index,
            )

        expected_ids = list(
            Post.objects.filter(author__in=[self.bob, self.carol])
            .order_by("-created_at", "-id")
            .values_list("id", flat=True)
        )
        self.assertEqual(len(expected_ids), 12)
        self.client.force_login(self.alice)

        first_response = self.client.get(reverse("following"))
        second_response = self.client.get(reverse("following"), {"page": 2})

        first_ids = [post.pk for post in first_response.context["posts"]]
        second_ids = [post.pk for post in second_response.context["posts"]]
        self.assertEqual(first_ids, expected_ids[:10])
        self.assertEqual(second_ids, expected_ids[10:])
        self.assertEqual(first_ids + second_ids, expected_ids)
        self.assertNotIn(
            self.make_post(self.alice, "Not in feed").pk,
            first_ids + second_ids,
        )
        self.assertContains(first_response, 'href="?page=2"')
        self.assertContains(second_response, 'href="?page=1"')
        self.assertContains(second_response, "Page 2 of 2")

    def test_following_ten_posts_exactly_has_no_pagination(self):
        Follow.objects.create(follower=self.alice, following=self.bob)
        for index in range(10):
            self.make_post(self.bob, f"Bob post {index}", minutes_ago=20 - index)
        self.client.force_login(self.alice)

        response = self.client.get(reverse("following"))

        self.assertEqual(response.context["page_obj"].paginator.num_pages, 1)
        self.assertEqual(len(response.context["posts"]), 10)
        self.assertNotContains(response, "pagination-link")


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


class AuthTests(NetworkTestCase):
    def test_register_creates_user_logs_in_and_redirects(self):
        response = self.client.post(
            reverse("register"),
            {
                "username": "newuser",
                "email": "new@example.com",
                "password": "secret123",
                "confirmation": "secret123",
            },
        )

        self.assertRedirects(response, reverse("index"))
        user = User.objects.get(username="newuser")
        self.assertEqual(user.email, "new@example.com")
        self.assertTrue(user.check_password("secret123"))
        self.assertIn("_auth_user_id", self.client.session)
        self.assertEqual(
            self.client.get(reverse("following")).status_code,
            200,
        )

    def test_register_rejects_mismatched_passwords(self):
        response = self.client.post(
            reverse("register"),
            {
                "username": "newuser",
                "email": "new@example.com",
                "password": "secret123",
                "confirmation": "different",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Passwords must match.")
        self.assertFalse(User.objects.filter(username="newuser").exists())

    def test_register_rejects_duplicate_username_case_insensitively(self):
        response = self.client.post(
            reverse("register"),
            {
                "username": "ALICE",
                "email": "other@example.com",
                "password": "secret123",
                "confirmation": "secret123",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Username already taken.")
        self.assertEqual(User.objects.filter(username__iexact="alice").count(), 1)

    def test_register_rejects_blank_username_or_password(self):
        cases = [
            (
                {"username": "  ", "password": "secret123", "confirmation": "secret123"},
                "Username is required.",
            ),
            (
                {"username": "newuser", "password": "", "confirmation": ""},
                "Password is required.",
            ),
        ]
        for data, message in cases:
            with self.subTest(message=message):
                response = self.client.post(reverse("register"), data)
                self.assertContains(response, message)
        self.assertFalse(User.objects.filter(username="newuser").exists())

    def test_register_honors_safe_next_and_ignores_external_next(self):
        response = self.client.post(
            reverse("register") + "?next=/following",
            {
                "username": "newuser",
                "password": "secret123",
                "confirmation": "secret123",
            },
        )
        self.assertRedirects(response, reverse("following"), fetch_redirect_response=False)

        self.client.logout()
        response = self.client.post(
            reverse("register"),
            {
                "username": "seconduser",
                "password": "secret123",
                "confirmation": "secret123",
                "next": "https://evil.example/phish",
            },
        )
        self.assertRedirects(response, reverse("index"), fetch_redirect_response=False)

    def test_login_rejects_invalid_or_missing_credentials(self):
        for data in (
            {"username": "alice", "password": "wrong-password"},
            {"username": "alice"},
            {},
        ):
            with self.subTest(data=data):
                response = self.client.post(reverse("login"), data)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Invalid username and/or password.")
                self.assertNotIn("_auth_user_id", self.client.session)

    def test_login_success_and_safe_next_redirect(self):
        response = self.client.post(
            reverse("login"),
            {
                "username": "alice",
                "password": "password123",
                "next": "/following",
            },
        )

        self.assertRedirects(response, reverse("following"), fetch_redirect_response=False)
        self.assertIn("_auth_user_id", self.client.session)

    def test_login_default_redirect_and_external_next_is_ignored(self):
        response = self.client.post(
            reverse("login"),
            {
                "username": "alice",
                "password": "password123",
                "next": "https://evil.example/phish",
            },
        )
        self.assertRedirects(response, reverse("index"), fetch_redirect_response=False)

    def test_login_page_preserves_next_and_username_after_error(self):
        response = self.client.post(
            reverse("login") + "?next=/following",
            {"username": "alice", "password": "bad"},
        )
        self.assertContains(response, 'name="next" value="/following"')
        self.assertContains(response, 'value="alice"')

    def test_logout_logs_out_and_redirects_to_index(self):
        self.client.force_login(self.alice)

        response = self.client.get(reverse("logout"))

        self.assertRedirects(response, reverse("index"))
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(
            self.client.get(reverse("following")).status_code,
            302,
        )


# ---------------------------------------------------------------------------
# JSON API: posts
# ---------------------------------------------------------------------------


class PostApiTests(NetworkTestCase):
    def setUp(self):
        super().setUp()
        self.create_url = reverse("api_create_post")

    def test_create_post_requires_authentication(self):
        response = self.post_json(self.create_url, {"content": "Hello"})

        self.assertEqual(response.status_code, 401)
        self.assertIn("error", response.json())
        self.assertEqual(Post.objects.count(), 0)

    def test_create_post_rejects_wrong_method(self):
        self.client.force_login(self.alice)

        response = self.client.get(self.create_url)

        self.assertEqual(response.status_code, 405)
        self.assertEqual(response.headers["Allow"], "POST")
        self.assertIn("error", response.json())

    def test_create_post_rejects_invalid_payloads(self):
        self.client.force_login(self.alice)
        invalid_bodies = [
            "",
            "{not json",
            "null",
            json.dumps(["content"]),
            json.dumps("content"),
            json.dumps({}),
            json.dumps({"content": None}),
            json.dumps({"content": 42}),
            json.dumps({"content": "   \n\t  "}),
        ]

        for body in invalid_bodies:
            with self.subTest(body=body):
                response = self.client.post(
                    self.create_url, data=body, content_type="application/json"
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.json())

        self.assertEqual(Post.objects.count(), 0)

    def test_create_post_success_returns_serialized_post(self):
        self.client.force_login(self.alice)

        response = self.post_json(
            self.create_url, {"content": "  Hello\nworld  "}
        )

        self.assertEqual(response.status_code, 201)
        payload = response.json()["post"]
        post = Post.objects.get()
        self.assertEqual(post.author, self.alice)
        self.assertEqual(post.content, "Hello\nworld")
        self.assertEqual(payload["id"], post.pk)
        self.assertEqual(payload["author"], "alice")
        self.assertEqual(
            payload["author_url"], reverse("profile", args=["alice"])
        )
        self.assertEqual(payload["content"], "Hello\nworld")
        self.assertEqual(payload["like_count"], 0)
        self.assertFalse(payload["liked_by_me"])
        self.assertTrue(payload["can_edit"])
        self.assertFalse(payload["edited"])
        self.assertEqual(
            payload["like_url"], reverse("api_like_post", args=[post.pk])
        )
        self.assertEqual(
            payload["edit_url"], reverse("api_edit_post", args=[post.pk])
        )
        self.assertIn("created_at", payload)
        self.assertIn("created_at_display", payload)

    def test_edit_post_requires_authentication(self):
        post = self.make_post(self.alice, "Original")
        url = reverse("api_edit_post", args=[post.pk])

        response = self.post_json(url, {"content": "Changed"}, method="put")

        self.assertEqual(response.status_code, 401)
        post.refresh_from_db()
        self.assertEqual(post.content, "Original")

    def test_edit_post_is_forbidden_for_other_users(self):
        post = self.make_post(self.alice, "Original")
        self.client.force_login(self.bob)

        response = self.post_json(
            reverse("api_edit_post", args=[post.pk]),
            {"content": "Hijacked"},
            method="put",
        )

        self.assertEqual(response.status_code, 403)
        self.assertIn("error", response.json())
        post.refresh_from_db()
        self.assertEqual(post.content, "Original")
        self.assertFalse(post.is_edited)

    def test_edit_unknown_post_returns_404(self):
        self.client.force_login(self.alice)

        response = self.post_json(
            reverse("api_edit_post", args=[99999]),
            {"content": "Changed"},
            method="put",
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"], "Post not found.")

    def test_edit_post_rejects_invalid_payloads(self):
        post = self.make_post(self.alice, "Original")
        self.client.force_login(self.alice)
        url = reverse("api_edit_post", args=[post.pk])

        for body in (
            "",
            "{bad json",
            json.dumps([]),
            json.dumps({}),
            json.dumps({"content": ""}),
            json.dumps({"content": "   "}),
            json.dumps({"content": 123}),
        ):
            with self.subTest(body=body):
                response = self.client.put(
                    url, data=body, content_type="application/json"
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.json())

        post.refresh_from_db()
        self.assertEqual(post.content, "Original")
        self.assertFalse(post.is_edited)

    def test_edit_post_rejects_wrong_methods(self):
        post = self.make_post(self.alice, "Original")
        self.client.force_login(self.alice)
        url = reverse("api_edit_post", args=[post.pk])

        for method in ("get", "post", "delete"):
            with self.subTest(method=method):
                response = getattr(self.client, method)(url)
                self.assertEqual(response.status_code, 405)
                self.assertIn("error", response.json())

    def test_edit_post_success_with_put_and_patch(self):
        post = self.make_post(self.alice, "Original")
        self.client.force_login(self.alice)
        url = reverse("api_edit_post", args=[post.pk])

        put_response = self.post_json(url, {"content": "  First edit  "}, method="put")
        self.assertEqual(put_response.status_code, 200)
        payload = put_response.json()["post"]
        self.assertEqual(payload["content"], "First edit")
        self.assertTrue(payload["edited"])
        self.assertTrue(payload["can_edit"])
        post.refresh_from_db()
        self.assertEqual(post.content, "First edit")
        self.assertTrue(post.is_edited)

        patch_response = self.post_json(url, {"content": "Second edit"}, method="patch")
        self.assertEqual(patch_response.status_code, 200)
        post.refresh_from_db()
        self.assertEqual(post.content, "Second edit")
        self.assertTrue(post.is_edited)
        self.assertEqual(patch_response.json()["post"]["content"], "Second edit")


# ---------------------------------------------------------------------------
# JSON API: likes
# ---------------------------------------------------------------------------


class LikeApiTests(NetworkTestCase):
    def setUp(self):
        super().setUp()
        self.post = self.make_post(self.bob, "Like me")
        self.url = reverse("api_like_post", args=[self.post.pk])

    def test_like_and_unlike_require_authentication(self):
        for method in ("post", "delete"):
            with self.subTest(method=method):
                response = getattr(self.client, method)(self.url)
                self.assertEqual(response.status_code, 401)
                self.assertIn("error", response.json())
        self.assertEqual(Like.objects.count(), 0)

    def test_like_and_unlike_are_idempotent(self):
        self.client.force_login(self.alice)

        like_response = self.client.post(self.url)
        self.assertEqual(like_response.status_code, 200)
        self.assertEqual(like_response.json(), {"liked": True, "like_count": 1})
        self.assertEqual(Like.objects.count(), 1)

        duplicate_like = self.client.post(self.url)
        self.assertEqual(duplicate_like.status_code, 200)
        self.assertEqual(duplicate_like.json(), {"liked": True, "like_count": 1})
        self.assertEqual(Like.objects.count(), 1)

        unlike_response = self.client.delete(self.url)
        self.assertEqual(unlike_response.status_code, 200)
        self.assertEqual(unlike_response.json(), {"liked": False, "like_count": 0})
        self.assertEqual(Like.objects.count(), 0)

        duplicate_unlike = self.client.delete(self.url)
        self.assertEqual(duplicate_unlike.status_code, 200)
        self.assertEqual(duplicate_unlike.json(), {"liked": False, "like_count": 0})

    def test_likes_from_multiple_users_are_counted(self):
        self.client.force_login(self.alice)
        self.client.post(self.url)
        self.client.force_login(self.bob)

        response = self.client.post(self.url)

        self.assertEqual(response.json(), {"liked": True, "like_count": 2})
        self.assertEqual(Like.objects.filter(post=self.post).count(), 2)

    def test_like_unknown_post_returns_404(self):
        self.client.force_login(self.alice)
        url = reverse("api_like_post", args=[99999])

        for method in ("post", "delete"):
            with self.subTest(method=method):
                response = getattr(self.client, method)(url)
                self.assertEqual(response.status_code, 404)
                self.assertIn("error", response.json())

    def test_like_rejects_wrong_method(self):
        self.client.force_login(self.alice)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 405)
        self.assertEqual(response.headers["Allow"], "POST, DELETE")
        self.assertIn("error", response.json())


# ---------------------------------------------------------------------------
# JSON API: follows
# ---------------------------------------------------------------------------


class FollowApiTests(NetworkTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("api_follow_user", args=["bob"])

    def test_follow_and_unfollow_require_authentication(self):
        for method in ("post", "delete"):
            with self.subTest(method=method):
                response = getattr(self.client, method)(self.url)
                self.assertEqual(response.status_code, 401)
                self.assertIn("error", response.json())
        self.assertEqual(Follow.objects.count(), 0)

    def test_follow_and_unfollow_are_idempotent(self):
        self.client.force_login(self.alice)

        follow_response = self.client.post(self.url)
        self.assertEqual(follow_response.status_code, 200)
        self.assertEqual(
            follow_response.json(), {"following": True, "followers_count": 1}
        )
        self.assertTrue(
            Follow.objects.filter(follower=self.alice, following=self.bob).exists()
        )

        duplicate_follow = self.client.post(self.url)
        self.assertEqual(duplicate_follow.status_code, 200)
        self.assertEqual(
            duplicate_follow.json(), {"following": True, "followers_count": 1}
        )
        self.assertEqual(Follow.objects.count(), 1)

        unfollow_response = self.client.delete(self.url)
        self.assertEqual(unfollow_response.status_code, 200)
        self.assertEqual(
            unfollow_response.json(), {"following": False, "followers_count": 0}
        )
        self.assertEqual(Follow.objects.count(), 0)

        duplicate_unfollow = self.client.delete(self.url)
        self.assertEqual(duplicate_unfollow.status_code, 200)
        self.assertEqual(
            duplicate_unfollow.json(), {"following": False, "followers_count": 0}
        )

    def test_followers_count_updates_with_multiple_followers(self):
        self.client.force_login(self.alice)
        self.client.post(self.url)
        self.client.force_login(self.carol)

        follow_response = self.client.post(self.url)
        self.assertEqual(
            follow_response.json(), {"following": True, "followers_count": 2}
        )

        unfollow_response = self.client.delete(self.url)
        self.assertEqual(
            unfollow_response.json(), {"following": False, "followers_count": 1}
        )

    def test_cannot_follow_self(self):
        self.client.force_login(self.alice)
        url = reverse("api_follow_user", args=["alice"])

        response = self.client.post(url)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "You cannot follow yourself.")
        self.assertEqual(Follow.objects.count(), 0)

    def test_follow_unknown_user_returns_404(self):
        self.client.force_login(self.alice)
        url = reverse("api_follow_user", args=["nobody"])

        response = self.client.post(url)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"], "User not found.")

    def test_follow_rejects_wrong_method(self):
        self.client.force_login(self.alice)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 405)
        self.assertEqual(response.headers["Allow"], "POST, DELETE")
        self.assertIn("error", response.json())


# ---------------------------------------------------------------------------
# CSRF, seed_demo
# ---------------------------------------------------------------------------


class CsrfTests(NetworkTestCase):
    def test_api_mutations_require_csrf_token_from_page(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.alice)
        create_url = reverse("api_create_post")

        rejected = client.post(
            create_url,
            data=json.dumps({"content": "No token"}),
            content_type="application/json",
        )
        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(Post.objects.count(), 0)

        page = client.get(reverse("index"))
        match = re.search(
            r'<meta name="csrf-token" content="([^"]+)">', page.content.decode()
        )
        self.assertIsNotNone(match)
        self.assertIn("csrftoken", page.cookies)

        accepted = client.post(
            create_url,
            data=json.dumps({"content": "With token"}),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=match.group(1),
        )
        self.assertEqual(accepted.status_code, 201)
        self.assertEqual(Post.objects.get().content, "With token")


class SeedDemoTests(FastPasswordTestCase):
    def test_seed_demo_creates_data_and_is_idempotent(self):
        output = StringIO()
        call_command("seed_demo", stdout=output)

        self.assertEqual(User.objects.count(), 4)
        self.assertEqual(Post.objects.count(), 21)
        self.assertEqual(Like.objects.count(), 38)
        self.assertEqual(Follow.objects.count(), 8)
        self.assertIsNotNone(
            authenticate(username="alice", password="password123")
        )
        self.assertEqual(
            Follow.objects.filter(follower__username="alice").count(), 2
        )
        self.assertEqual(
            Follow.objects.filter(following__username="alice").count(), 3
        )
        self.assertFalse(Post.objects.filter(is_edited=True).exists())
        for post in Post.objects.all():
            self.assertEqual(post.created_at, post.updated_at)

        second_output = StringIO()
        call_command("seed_demo", stdout=second_output)

        self.assertEqual(User.objects.count(), 4)
        self.assertEqual(Post.objects.count(), 21)
        self.assertEqual(Like.objects.count(), 38)
        self.assertEqual(Follow.objects.count(), 8)
        self.assertIn("+0 users", second_output.getvalue())

    def test_seeded_alice_following_feed_is_paginated(self):
        call_command("seed_demo", stdout=StringIO())
        self.client.login(username="alice", password="password123")

        first_page = self.client.get(reverse("following"))
        second_page = self.client.get(reverse("following"), {"page": 2})

        self.assertEqual(len(first_page.context["posts"]), 10)
        self.assertEqual(len(second_page.context["posts"]), 3)
        self.assertEqual(
            first_page.context["page_obj"].paginator.count, 13
        )
        self.assertContains(first_page, "Page 1 of 2")
        self.assertContains(second_page, "Page 2 of 2")

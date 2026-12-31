from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from network.models import Follow, Like, Post, User

DEMO_PASSWORD = "password123"

DEMO_USERS = [
    ("alice", "alice@example.com"),
    ("bob", "bob@example.com"),
    ("carol", "carol@example.com"),
    ("dave", "dave@example.com"),
]

# Newest first. Each entry is (username, content).
DEMO_POSTS = [
    ("alice", "Just shipped my first Django project of the term — still can't believe how much clicked this week. 🚀"),
    ("bob", "Hot take: a good README is part of the product, not an afterthought."),
    ("carol", "Spent the morning debugging a CSS grid... turns out it was a missing closing brace. Classic."),
    ("dave", "Anyone else think pagination is weirdly satisfying? Page 1 of 2, let's go."),
    ("alice", "Coffee count today: 3. Bugs fixed: 4. Ratio acceptable."),
    ("bob", "Currently reading about database indexes. Ask me about composite keys in an hour."),
    ("carol", "Tiny win: my tests passed on the first run. Suspicious, but I'll take it."),
    ("dave", "Design tip: whitespace is not wasted space."),
    ("alice", "Weekend plan: refactor, walk outside, repeat."),
    ("bob", "Unpopular opinion: dark mode is great, but a clean light theme hits different in the morning."),
    ("carol", "Found a bug that only happens on Fridays. I'm choosing not to investigate."),
    ("dave", "Finally organized my bookmarks. Future me says thanks."),
    ("alice", "Question for the room: tabs or spaces? (There is only one correct answer.)"),
    ("bob", "A short break away from the keyboard often solves more than another hour of staring."),
    ("carol", "Accessibility is not a feature you add at the end. It's how you build from the start."),
    ("bob", "Today I learned that naming things well is 80% of programming."),
    ("carol", "My desk has three monitors and one plant. The plant is the most reliable."),
    ("alice", "Small reminder: progress beats perfection. Ship the thing."),
    ("bob", "If at first you don't succeed, read the traceback. Then read it again."),
    ("carol", "Reading week goal: finish the backlog and maybe touch grass."),
    ("bob", "A good playlist can turn a boring refactor into a montage."),
]

# (post index, username of the user who likes it)
DEMO_LIKES = [
    (0, "bob"), (0, "carol"), (0, "dave"),
    (1, "alice"), (1, "carol"),
    (2, "alice"), (2, "bob"), (2, "dave"),
    (3, "alice"), (3, "bob"),
    (4, "bob"), (4, "dave"),
    (5, "alice"), (5, "carol"),
    (6, "alice"), (6, "bob"),
    (7, "alice"), (7, "carol"), (7, "dave"),
    (9, "alice"), (9, "carol"),
    (10, "bob"),
    (12, "bob"), (12, "carol"), (12, "dave"),
    (13, "alice"), (13, "dave"),
    (14, "alice"), (14, "bob"),
    (15, "alice"), (15, "carol"),
    (17, "bob"), (17, "carol"), (17, "dave"),
    (18, "alice"),
    (19, "bob"),
    (20, "alice"), (20, "carol"),
]

# (follower, following)
DEMO_FOLLOWS = [
    ("alice", "bob"),
    ("alice", "carol"),
    ("bob", "alice"),
    ("bob", "carol"),
    ("carol", "alice"),
    ("carol", "dave"),
    ("dave", "alice"),
    ("dave", "bob"),
]


class Command(BaseCommand):
    help = "Seed demo users, posts, likes, and follows (idempotent)."

    @transaction.atomic
    def handle(self, *args, **options):
        users = {}
        created_users = 0
        for username, email in DEMO_USERS:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={"email": email},
            )
            if created:
                user.set_password(DEMO_PASSWORD)
                user.save(update_fields=["password"])
                created_users += 1
            users[username] = user

        now = timezone.now()
        posts = []
        created_posts = 0
        for index, (username, content) in enumerate(DEMO_POSTS):
            post, created = Post.objects.get_or_create(
                author=users[username],
                content=content,
            )
            if created:
                timestamp = now - timedelta(hours=(index + 1) * 6)
                Post.objects.filter(pk=post.pk).update(
                    created_at=timestamp,
                    updated_at=timestamp,
                )
                created_posts += 1
            posts.append(post)

        created_likes = 0
        for post_index, username in DEMO_LIKES:
            _, created = Like.objects.get_or_create(
                post=posts[post_index],
                user=users[username],
            )
            if created:
                created_likes += 1

        created_follows = 0
        for follower_name, following_name in DEMO_FOLLOWS:
            _, created = Follow.objects.get_or_create(
                follower=users[follower_name],
                following=users[following_name],
            )
            if created:
                created_follows += 1

        self.stdout.write(
            self.style.SUCCESS(
                "Demo data ready: "
                f"+{created_users} users, +{created_posts} posts, "
                f"+{created_likes} likes, +{created_follows} follows."
            )
        )
        self.stdout.write(
            "Demo accounts: alice, bob, carol, dave "
            f"(password: {DEMO_PASSWORD})."
        )

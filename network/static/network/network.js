(() => {
    "use strict";

    const POSTS_PER_PAGE = 10;
    const editState = new WeakMap();

    // ---------------------------------------------------------------------
    // Helpers
    // ---------------------------------------------------------------------

    function getCookie(name) {
        const cookies = document.cookie ? document.cookie.split(";") : [];
        for (const cookie of cookies) {
            const [key, ...rest] = cookie.trim().split("=");
            if (key === name) {
                return decodeURIComponent(rest.join("="));
            }
        }
        return "";
    }

    function getCsrfToken() {
        const meta = document.querySelector('meta[name="csrf-token"]');
        const metaToken = meta && meta.content ? meta.content.trim() : "";
        return metaToken || getCookie("csrftoken");
    }

    function showError(element, message) {
        if (!element) {
            return;
        }
        element.textContent = message || "";
        element.hidden = !message;
    }

    function setBusy(button, busy) {
        if (!button) {
            return;
        }
        button.disabled = Boolean(busy);
        button.classList.toggle("is-loading", Boolean(busy));
        button.setAttribute("aria-busy", busy ? "true" : "false");
    }

    function formatTimestamp(isoString) {
        const date = new Date(isoString);
        if (Number.isNaN(date.getTime())) {
            return "";
        }
        return new Intl.DateTimeFormat(undefined, {
            month: "short",
            day: "numeric",
            year: "numeric",
            hour: "numeric",
            minute: "2-digit",
        }).format(date);
    }

    async function apiRequest(url, { method = "GET", body } = {}) {
        const headers = {
            Accept: "application/json",
            "X-Requested-With": "XMLHttpRequest",
        };

        const options = {
            method,
            headers,
            credentials: "same-origin",
        };

        if (method !== "GET") {
            headers["X-CSRFToken"] = getCsrfToken();
        }
        if (body !== undefined) {
            headers["Content-Type"] = "application/json";
            options.body = JSON.stringify(body);
        }

        let response;
        try {
            response = await fetch(url, options);
        } catch (error) {
            throw new Error("Network error. Check your connection and try again.");
        }

        let data = null;
        const contentType = response.headers.get("content-type") || "";
        if (contentType.includes("application/json")) {
            try {
                data = await response.json();
            } catch (error) {
                data = null;
            }
        }

        if (!response.ok) {
            if (response.status === 401) {
                throw new Error("Your session has expired. Please log in again.");
            }
            if (response.status === 403 && !(data && data.error)) {
                throw new Error("You don't have permission to do that.");
            }
            throw new Error((data && data.error) || `Request failed (${response.status}).`);
        }

        return data;
    }

    // ---------------------------------------------------------------------
    // Like / unlike
    // ---------------------------------------------------------------------

    function updateLikeButton(button, liked, likeCount) {
        button.dataset.liked = liked ? "true" : "false";
        button.classList.toggle("liked", Boolean(liked));
        button.setAttribute("aria-pressed", liked ? "true" : "false");
        button.setAttribute("aria-label", liked ? "Unlike this post" : "Like this post");

        const countElement = button.querySelector(".like-count");
        if (countElement) {
            countElement.textContent = String(likeCount);
        }
        const labelElement = button.querySelector(".like-label");
        if (labelElement) {
            labelElement.textContent = liked ? "Liked" : "Like";
        }
    }

    async function handleLike(button) {
        if (button.disabled) {
            return;
        }

        const card = button.closest(".post-card");
        const errorElement = card ? card.querySelector(".post-error") : null;
        const wasLiked = button.dataset.liked === "true";
        const postId = button.dataset.postId;
        const url = button.dataset.likeUrl || `/api/posts/${encodeURIComponent(postId)}/like`;

        showError(errorElement, "");
        setBusy(button, true);

        try {
            const data = await apiRequest(url, {
                method: wasLiked ? "DELETE" : "POST",
            });
            updateLikeButton(button, data.liked, data.like_count);
        } catch (error) {
            showError(errorElement, error.message);
        } finally {
            setBusy(button, false);
        }
    }

    // ---------------------------------------------------------------------
    // Follow / unfollow
    // ---------------------------------------------------------------------

    function updateFollowButton(button, following) {
        button.dataset.following = following ? "true" : "false";
        button.classList.toggle("is-following", Boolean(following));
        button.setAttribute("aria-pressed", following ? "true" : "false");
        button.textContent = following ? "Unfollow" : "Follow";
    }

    async function handleFollow(button) {
        if (button.disabled) {
            return;
        }

        const errorElement = document.getElementById("follow-error");
        const wasFollowing = button.dataset.following === "true";
        const username = button.dataset.username || "";
        const url = button.dataset.followUrl
            || `/api/users/${encodeURIComponent(username)}/follow`;

        showError(errorElement, "");
        setBusy(button, true);

        try {
            const data = await apiRequest(url, {
                method: wasFollowing ? "DELETE" : "POST",
            });
            updateFollowButton(button, data.following);

            const followersElement = document.getElementById("followers-count");
            if (followersElement) {
                followersElement.textContent = String(data.followers_count);
            }
        } catch (error) {
            showError(errorElement, error.message);
        } finally {
            setBusy(button, false);
        }
    }

    // ---------------------------------------------------------------------
    // Edit post (inline textarea)
    // ---------------------------------------------------------------------

    function closeEdit(card, { restoreFocus = true } = {}) {
        const state = editState.get(card);
        if (!state) {
            return;
        }

        state.editor.remove();
        state.contentElement.hidden = false;
        if (state.editButton) {
            state.editButton.hidden = false;
        }
        editState.delete(card);
        card.classList.remove("is-editing");

        if (restoreFocus && state.editButton) {
            state.editButton.focus();
        }
    }

    function cancelEdit(card) {
        const state = editState.get(card);
        if (!state || state.saving) {
            return;
        }

        const errorElement = card.querySelector(".post-error");
        showError(errorElement, "");
        closeEdit(card);
    }

    function startEdit(card) {
        if (!card || editState.has(card) || card.dataset.canEdit !== "true") {
            return;
        }

        const contentElement = card.querySelector(".post-content");
        const editButton = card.querySelector(".edit-button");
        const footer = card.querySelector(".post-footer");
        const errorElement = card.querySelector(".post-error");
        if (!contentElement || !editButton || !footer) {
            return;
        }

        showError(errorElement, "");

        const editor = document.createElement("div");
        editor.className = "edit-area";

        const textarea = document.createElement("textarea");
        textarea.className = "edit-textarea";
        textarea.rows = 4;
        textarea.value = contentElement.textContent;
        textarea.setAttribute("aria-label", "Edit post content");

        const actions = document.createElement("div");
        actions.className = "edit-actions";

        const hint = document.createElement("span");
        hint.className = "edit-hint";
        hint.textContent = "Ctrl + Enter to save · Esc to cancel";

        const buttons = document.createElement("div");
        buttons.className = "edit-buttons";

        const saveButton = document.createElement("button");
        saveButton.type = "button";
        saveButton.className = "btn btn-primary btn-sm edit-save";
        saveButton.textContent = "Save";

        const cancelButton = document.createElement("button");
        cancelButton.type = "button";
        cancelButton.className = "btn btn-ghost btn-sm edit-cancel";
        cancelButton.textContent = "Cancel";

        buttons.append(saveButton, cancelButton);
        actions.append(hint, buttons);
        editor.append(textarea, actions);

        contentElement.hidden = true;
        contentElement.insertAdjacentElement("afterend", editor);
        editButton.hidden = true;
        card.classList.add("is-editing");

        const state = {
            contentElement,
            editButton,
            editor,
            textarea,
            saveButton,
            cancelButton,
            saving: false,
            originalContent: contentElement.textContent,
        };
        editState.set(card, state);

        saveButton.addEventListener("click", () => saveEdit(card));
        cancelButton.addEventListener("click", () => cancelEdit(card));

        textarea.addEventListener("keydown", (event) => {
            if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
                event.preventDefault();
                saveEdit(card);
            } else if (event.key === "Escape") {
                event.preventDefault();
                cancelEdit(card);
            }
        });

        textarea.focus();
        textarea.setSelectionRange(textarea.value.length, textarea.value.length);
    }

    async function saveEdit(card) {
        const state = editState.get(card);
        if (!state || state.saving) {
            return;
        }

        const errorElement = card.querySelector(".post-error");
        const content = state.textarea.value.trim();

        if (!content) {
            showError(errorElement, "Post content cannot be empty.");
            state.textarea.focus();
            return;
        }

        if (content === state.originalContent.trim()) {
            showError(errorElement, "");
            closeEdit(card);
            return;
        }

        showError(errorElement, "");

        const url = card.dataset.editUrl || `/api/posts/${encodeURIComponent(card.dataset.postId)}`;
        const originalButtonText = state.saveButton.textContent;

        state.saving = true;
        state.textarea.disabled = true;
        state.saveButton.textContent = "Saving…";
        setBusy(state.saveButton, true);
        state.cancelButton.disabled = true;

        try {
            const data = await apiRequest(url, {
                method: "PUT",
                body: { content },
            });

            state.contentElement.textContent = data.post.content;
            state.originalContent = data.post.content;

            const editedBadge = card.querySelector(".edited-badge");
            if (editedBadge) {
                editedBadge.hidden = !data.post.edited;
            }

            closeEdit(card);
        } catch (error) {
            showError(errorElement, error.message);
            state.saving = false;
            state.textarea.disabled = false;
            state.saveButton.textContent = originalButtonText;
            setBusy(state.saveButton, false);
            state.cancelButton.disabled = false;
            state.textarea.focus();
        }
    }

    // ---------------------------------------------------------------------
    // Build a post card for a freshly created post
    // ---------------------------------------------------------------------

    function createPostCard(post) {
        const article = document.createElement("article");
        article.className = "post-card card is-new";
        article.dataset.postId = String(post.id);
        article.dataset.canEdit = post.can_edit ? "true" : "false";
        article.dataset.likeUrl = post.like_url || `/api/posts/${encodeURIComponent(post.id)}/like`;
        article.dataset.editUrl = post.edit_url || `/api/posts/${encodeURIComponent(post.id)}`;

        const header = document.createElement("header");
        header.className = "post-header";

        const authorLink = document.createElement("a");
        authorLink.className = "post-author";
        authorLink.href = post.author_url || `/profile/${encodeURIComponent(post.author)}`;

        const avatar = document.createElement("span");
        avatar.className = "avatar avatar-sm";
        avatar.setAttribute("aria-hidden", "true");
        avatar.textContent = post.author.slice(0, 1).toUpperCase();

        const authorName = document.createElement("span");
        authorName.className = "post-author-name";
        authorName.textContent = post.author;

        authorLink.append(avatar, authorName);

        const time = document.createElement("time");
        time.className = "post-time";
        time.dateTime = post.created_at;
        time.textContent = post.created_at_display || formatTimestamp(post.created_at);

        header.append(authorLink, time);

        const body = document.createElement("div");
        body.className = "post-body";

        const content = document.createElement("p");
        content.className = "post-content";
        content.textContent = post.content;

        const editedBadge = document.createElement("span");
        editedBadge.className = "edited-badge";
        editedBadge.textContent = "Edited";
        editedBadge.hidden = !post.edited;

        const errorElement = document.createElement("p");
        errorElement.className = "post-error";
        errorElement.setAttribute("role", "alert");
        errorElement.hidden = true;

        body.append(content, editedBadge, errorElement);

        const footer = document.createElement("footer");
        footer.className = "post-footer";

        const likeButton = document.createElement("button");
        likeButton.type = "button";
        likeButton.className = `like-button${post.liked_by_me ? " liked" : ""}`;
        likeButton.dataset.postId = String(post.id);
        likeButton.dataset.likeUrl = article.dataset.likeUrl;
        likeButton.dataset.liked = post.liked_by_me ? "true" : "false";
        likeButton.setAttribute("aria-pressed", post.liked_by_me ? "true" : "false");
        likeButton.setAttribute("aria-label", post.liked_by_me ? "Unlike this post" : "Like this post");

        const likeIcon = document.createElement("span");
        likeIcon.className = "like-icon";
        likeIcon.setAttribute("aria-hidden", "true");
        likeIcon.textContent = "♥";

        const likeCount = document.createElement("span");
        likeCount.className = "like-count";
        likeCount.textContent = String(post.like_count);

        const likeLabel = document.createElement("span");
        likeLabel.className = "like-label";
        likeLabel.textContent = post.liked_by_me ? "Liked" : "Like";

        likeButton.append(likeIcon, likeCount, likeLabel);
        footer.append(likeButton);

        if (post.can_edit) {
            const editButton = document.createElement("button");
            editButton.type = "button";
            editButton.className = "post-action edit-button";
            editButton.textContent = "Edit";
            footer.append(editButton);
        }

        article.append(header, body, footer);
        return article;
    }

    // ---------------------------------------------------------------------
    // New post composer
    // ---------------------------------------------------------------------

    function initComposer() {
        const form = document.getElementById("new-post-form");
        if (!form) {
            return;
        }

        const textarea = document.getElementById("new-post-content");
        const submitButton = document.getElementById("new-post-submit");
        const errorElement = document.getElementById("composer-error");
        if (!textarea || !submitButton) {
            return;
        }

        form.addEventListener("submit", async (event) => {
            event.preventDefault();

            const content = textarea.value.trim();
            if (!content) {
                showError(errorElement, "Write something before posting.");
                textarea.focus();
                return;
            }

            showError(errorElement, "");
            const originalButtonText = submitButton.textContent;
            submitButton.textContent = "Posting…";
            setBusy(submitButton, true);

            try {
                const createUrl = form.dataset.createUrl || "/api/posts";
                const data = await apiRequest(createUrl, {
                    method: "POST",
                    body: { content },
                });

                const list = document.getElementById("posts-list");
                const page = list ? Number(list.dataset.page || "1") : 1;
                const cards = list ? list.querySelectorAll(".post-card") : [];
                const feedUrl = form.dataset.feedUrl || "/";

                // A new post always belongs on page 1. If this page is already
                // full, reloading keeps pagination counts and page 2 correct.
                if (!list || page !== 1 || cards.length >= POSTS_PER_PAGE) {
                    window.location.assign(feedUrl);
                    return;
                }

                const emptyState = document.getElementById("empty-state");
                if (emptyState) {
                    emptyState.remove();
                }

                list.prepend(createPostCard(data.post));
                textarea.value = "";
                textarea.focus();
            } catch (error) {
                showError(errorElement, error.message);
            } finally {
                submitButton.textContent = originalButtonText;
                setBusy(submitButton, false);
            }
        });
    }

    // ---------------------------------------------------------------------
    // Event wiring
    // ---------------------------------------------------------------------

    document.addEventListener("click", (event) => {
        const target = event.target instanceof Element ? event.target : null;
        if (!target) {
            return;
        }

        const likeButton = target.closest(".like-button");
        if (likeButton) {
            handleLike(likeButton);
            return;
        }

        const editButton = target.closest(".edit-button");
        if (editButton) {
            startEdit(editButton.closest(".post-card"));
            return;
        }

        const followButton = target.closest(".follow-button");
        if (followButton) {
            handleFollow(followButton);
        }
    });

    initComposer();
})();

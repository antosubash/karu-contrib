"""Routes for the Newsletter Studio and public newsletter endpoints."""

from __future__ import annotations

from collections.abc import Callable
from operator import attrgetter

from karu.auth import Authenticate, via
from karu.i18n import SetLocale
from karu.middleware import CacheHeaders, PreventStaleDatabaseReads, SecurityHeaders
from karu.rate import Throttle
from karu.routing import Router
from karu.session import EncryptCookies, StartSession, ValidateCSRFToken

from karu_contrib.newsletter.handlers import (
    issue_blocks,
    issues,
    lists,
    overview,
    public,
    sessions,
    subscribers,
)
from karu_contrib.newsletter.middleware import (
    RequireNewsletterAccess,
    SignedNewsletterLink,
    signed_in_user,
)
from karu_contrib.newsletter.urls import login_address


def routes_at(
    editor_path: str,
    public_path: str,
    session: StartSession,
    *,
    enable_archive: bool,
    subscribe_throttle: Throttle | None,
) -> Callable[[Router], None]:
    """Return a registrar callback mounting the Newsletter Studio and public routes."""

    def register(router: Router) -> None:
        studio = router.prefix(editor_path).name("newsletter.")
        studio.middleware(
            SecurityHeaders(),
            CacheHeaders(cache_control="no-store"),
            EncryptCookies(),
            session,
            via(signed_in_user).optional(),
            SetLocale(),
            ValidateCSRFToken(),
            PreventStaleDatabaseReads(),
        ).group(_studio_routes)

        pub = router.prefix(public_path).name("newsletter.public.")
        pub.middleware(
            SecurityHeaders(),
            SetLocale(),
        ).group(
            lambda r: _public_routes(
                r,
                enable_archive=enable_archive,
                subscribe_throttle=subscribe_throttle,
            )
        )

    return register


def _studio_routes(router: Router) -> None:
    router.get("/login", sessions.create).name("login")
    router.post("/login", sessions.store).middleware(
        Throttle(20, 60, prefix="newsletter_login", key_fn=attrgetter("ip_network"))
    ).name("login.store")
    router.post("/logout", sessions.destroy).name("logout")
    router.middleware(
        Authenticate(redirect_to=login_address),
        RequireNewsletterAccess(),
    ).group(_private_studio_routes)


def _private_studio_routes(router: Router) -> None:
    router.get("/", overview.index).name("index")

    router.get("/issues", issues.index).name("issues.index")
    router.get("/issues/new", issues.create).name("issues.create")
    router.post("/issues", issues.store).name("issues.store")
    router.post("/issues/import-md", issues.import_md).name("issues.import_md")
    router.post("/media/upload", issues.upload_image).name("media.upload")
    router.get("/issues/{issue}", issues.show).name("issues.show")
    router.get("/issues/{issue}/edit", issues.edit).name("issues.edit")
    router.post("/issues/{issue}", issues.update).name("issues.update")
    router.post("/issues/{issue}/duplicate", issues.duplicate).name("issues.duplicate")
    router.post("/issues/{issue}/save-template", issues.save_template).name("issues.save_template")
    router.post("/issues/{issue}/unschedule", issues.unschedule).name("issues.unschedule")
    router.post("/issues/{issue}/pause", issues.pause).name("issues.pause")
    router.post("/issues/{issue}/resume", issues.resume).name("issues.resume")
    router.post("/issues/{issue}/retry-failed", issues.retry_failed).name("issues.retry_failed")
    router.get("/issues/{issue}/blocks", issue_blocks.edit).name("issues.blocks.edit")
    router.put("/issues/{issue}/blocks", issue_blocks.update).name("issues.blocks.update")
    router.get("/issues/{issue}/send", issues.confirm_send).name("issues.confirm_send")
    router.post("/issues/{issue}/send", issues.send).name("issues.send")
    router.post("/issues/{issue}/test", issues.test_send).middleware(
        Throttle(10, 600, prefix="karu-newsletter-test-send")
    ).name("issues.test")
    router.get("/issues/{issue}/delete", issues.confirm_delete).name("issues.delete")
    router.post("/issues/{issue}/delete", issues.destroy).name("issues.destroy")

    router.get("/subscribers", subscribers.index).name("subscribers.index")
    router.post("/subscribers", subscribers.store).name("subscribers.store")
    router.post("/subscribers/import", subscribers.import_csv).name("subscribers.import")
    router.post("/subscribers/bulk", subscribers.bulk_action).name("subscribers.bulk")
    router.get("/subscribers/{subscriber}/edit", subscribers.edit).name("subscribers.edit")
    router.post("/subscribers/{subscriber}", subscribers.update).name("subscribers.update")
    router.get("/subscribers/{subscriber}/delete", subscribers.confirm_delete).name(
        "subscribers.delete"
    )
    router.post("/subscribers/{subscriber}/delete", subscribers.destroy).name("subscribers.destroy")

    router.get("/lists", lists.index).name("lists.index")
    router.get("/lists/new", lists.create).name("lists.create")
    router.post("/lists", lists.store).name("lists.store")
    router.get("/lists/{list}/edit", lists.edit).name("lists.edit")
    router.post("/lists/{list}", lists.update).name("lists.update")
    router.get("/lists/{list}/delete", lists.confirm_delete).name("lists.delete")
    router.post("/lists/{list}/delete", lists.destroy).name("lists.destroy")


def _public_routes(
    router: Router,
    *,
    enable_archive: bool,
    subscribe_throttle: Throttle | None,
) -> None:
    if subscribe_throttle is not None:
        router.middleware(subscribe_throttle).post("/subscribe", public.store_subscribe).name(
            "subscribe"
        )
    else:
        router.post("/subscribe", public.store_subscribe).name("subscribe")

    if enable_archive:
        router.get("/", public.archive_index).name("archive.index")
        router.get("/feed.xml", public.rss_feed).name("archive.rss")
        router.get("/atom.xml", public.atom_feed).name("archive.atom")
        router.get("/issues/{slug}", public.archive_show).name("archive.show")

    router.post("/webhooks/bounce", public.bounce_webhook).name("webhooks.bounce")
    router.get("/t/o/{token}", public.track_open).name("track_open")
    router.get("/t/c/{token}", public.track_click).name("track_click")

    router.middleware(
        CacheHeaders(cache_control="no-store"),
        SecurityHeaders(
            content_security_policy=None,
            frame_options=None,
            referrer_policy="no-referrer",
            permissions_policy=None,
        ),
        SignedNewsletterLink(),
    ).group(_signed_public_routes)


def _signed_public_routes(router: Router) -> None:
    router.get("/confirm/{subscriber}", public.show_confirm).name("confirm")
    router.post("/confirm/{subscriber}", public.store_confirm).name("confirm.store")
    router.get("/unsubscribe/{subscriber}", public.show_unsubscribe).name("unsubscribe")
    router.post("/unsubscribe/{subscriber}", public.store_unsubscribe).name("unsubscribe.store")
    router.get("/preferences/{subscriber}", public.show_preferences).name("preferences")
    router.post("/preferences/{subscriber}", public.update_preferences).name("preferences.update")

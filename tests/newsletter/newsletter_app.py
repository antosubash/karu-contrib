"""Shared minimal Karu app fixture for ``karu_contrib.newsletter`` tests."""

from __future__ import annotations

import re
from typing import Any

from karu import App, Options, db, orm
from karu.auth import ModelUsers
from karu.config import read_testing_env
from karu.migrate import Migration
from karu.schema import Blueprint, Schema
from karu.testing import TestClient
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from karu_contrib.newsletter import ListConfig, NewsletterPackage, anyone

_CSRF_RE = re.compile(r'name="_token"\s+value="([^"]+)"')


class AppBase(orm.Model, DeclarativeBase):
    """Test app model base."""


class User(orm.Timestamps, AppBase):
    """Minimal authenticatable user model for newsletter tests."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    name: Mapped[str]
    email: Mapped[str]
    password: Mapped[str] = mapped_column(info=orm.HIDDEN)
    remember_token_hash: Mapped[str | None] = mapped_column(default=None, info=orm.HIDDEN)
    is_staff: Mapped[bool] = mapped_column(default=True)

    def auth_id(self) -> int:
        return self.id

    def auth_password(self) -> str:
        return self.password

    def remember_token(self) -> str | None:
        return self.remember_token_hash

    def set_remember_token(self, token: str | None) -> None:
        self.remember_token_hash = token


async def _create_users(schema: Schema) -> None:
    def define(t: Blueprint) -> None:
        t.id()
        t.string("name", 120)
        t.string("email", 255).unique()
        t.string("password", 255)
        t.string("remember_token_hash", 255).nullable()
        t.boolean("is_staff").default(True)
        t.timestamps_tz()

    await schema.create("users", define)


USER_MIGRATION = Migration(name="0001_create_users", up=_create_users)


def sample_lists() -> tuple[ListConfig, ...]:
    return (
        ListConfig(
            slug="weekly",
            name="Weekly Digest",
            description="Every Friday",
            is_default=True,
            is_public=True,
        ),
        ListConfig(
            slug="releases",
            name="Release Notes",
            description="Product updates",
            is_default=False,
            is_public=True,
        ),
        ListConfig(
            slug="vip",
            name="VIP",
            description="Internal list",
            is_default=False,
            is_public=False,
        ),
    )


def build_options(
    pkg: NewsletterPackage | None = None,
    *,
    extra_packages: tuple[Any, ...] = (),
    extra_env: dict[str, str] | None = None,
) -> Options:
    env = read_testing_env(
        {
            "APP_NAME": "Karu Newsletter Test",
            "APP_URL": "http://testserver",
            "MAIL_MAILER": "memory",
            "MAIL_FROM_ADDRESS": "news@example.com",
            "MAIL_FROM_NAME": "Karu News",
            "DB_CONNECTION": "sqlite",
            "DB_DATABASE": ":memory:",
            "QUEUE_DRIVER": "sync",
            **(extra_env or {}),
        }
    )
    nl_pkg = pkg or NewsletterPackage(
        can_edit=anyone,
        lists=sample_lists(),
        subscribe_throttle=None,
    )
    return Options(
        env=env,
        packages=(nl_pkg, *extra_packages),
        users=ModelUsers(User),
        migrations=(USER_MIGRATION,),
    )


async def seed_editor(
    app: App, email: str = "editor@example.com", password: str = "secret123456"
) -> User:
    async with app.scope():
        hashed = await app.hasher.make(password)
        async with db.session() as session:
            user = User(name="Editor", email=email, password=hashed, is_staff=True)
            session.add(user)
            await session.flush()
            return user


def csrf_from(html: str) -> str:
    match = _CSRF_RE.search(html)
    assert match is not None, "CSRF token not found in HTML"
    return match.group(1)


async def login_studio(
    client: TestClient,
    email: str = "editor@example.com",
    password: str = "secret123456",
    prefix: str = "/newsletter-studio",
) -> None:
    page = await client.get(f"{prefix}/login")
    assert page.status_code == 200
    token = csrf_from(page.text)
    resp = await client.post(
        f"{prefix}/login",
        data={"_token": token, "email": email, "password": password},
    )
    assert resp.status_code in (302, 303)

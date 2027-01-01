# karu_contrib.sharing

Generic row-level resource sharing for Karu applications (`karu-contrib[sharing]`).

`karu_contrib.sharing` lets you share any database row (documents, projects, dashboards, files,
and more) with users, teams, or custom subjects, with optional role hierarchies, automatic
expiration, single-query SQLAlchemy filtering, policy helpers, and an in-memory test fake.

## Installation

```bash
uv add "karu-contrib[sharing]"
```

## Quick Start

Register `SharingPackage` in your `Options`:

```python
import karu
from karu_contrib.sharing import SharingPackage

app = karu.App(
    karu.Options(
        packages=(
            SharingPackage(
                roles={
                    "owner": ("editor",),
                    "editor": ("viewer",),
                    "viewer": (),
                },
            ),
        ),
    )
)
```

Run migrations to create the `sharing_resource_shares` table:

```bash
uv run python main.py migrate
```

## Granting, Checking, and Revoking Shares

Use the top-level async helpers (or `karu.services_of(ShareManager)`):

```python
from datetime import timedelta
from karu.dates import now
from karu_contrib.sharing import (
    get_share,
    grant,
    has_access,
    list_shared_ids,
    list_shares,
    prune_expired,
    revoke,
    revoke_all,
)

# Grant a share (idempotent upsert: re-granting updates role, granted_by, expires_at, updated_at)
await grant(document, alice, "editor", granted_by=owner)

# Time-limited share (must be timezone-aware, e.g. from karu.dates.now())
await grant(document, contractor, "viewer", expires_at=now() + timedelta(days=7))

# Share with a team or custom subject type
await grant(document, ("team", team.id), "viewer")

# Check access (automatically excludes expired shares and respects role hierarchy)
can_view = await has_access(document, alice, role="viewer")  # True ("editor" implies "viewer")
can_own = await has_access(document, alice, role="owner")  # False

# Inspect active shares
share = await get_share(document, alice)
all_shares = await list_shares(document)  # excludes expired by default
doc_ids = await list_shared_ids(Document, alice, role="viewer")

# Revoke and clean up
await revoke(document, contractor)
await revoke_all(document)  # clean up all shares when deleting a resource
await prune_expired()  # delete all shares where expires_at <= now()
```

Resources can be passed as SQLAlchemy ORM model instances (resolved via `__tablename__` and
primary key), `(resource_type, resource_id)` tuples, or `ResourceRef`. Subjects can be passed as
user objects (with `auth_id()` or `.id`), plain IDs (`int`, `str`, `UUID`, defaulting
to `subject_type="user"`), `(subject_type, subject_id)` tuples, or `SubjectRef`.

## Filtering Queries with `where_accessible()`

Filter any SQLAlchemy `select(Model)` to rows owned by **or** actively shared with a subject in a
single SQL query (compatible with both SQLite and PostgreSQL for integer, string, ULID, and UUID
primary keys):

```python
import sqlalchemy as sa
from karu import db
from karu_contrib.sharing import where_accessible

async with db.session(read_only=True) as session:
    stmt = where_accessible(
        sa.select(Document).order_by(Document.id),
        Document,
        current_user,
        owner_column="user_id",  # pass None if the model has no owner column
        role="viewer",  # optional: respects role hierarchy
    )
    documents = list((await session.execute(stmt)).scalars().all())
```

For custom query composition, use `shared_resource_ids_subquery(Document, current_user, roles=...)`.

## Policy Helper

Check ownership or active share access in policies and Karu abilities:

```python
from karu.auth import Ability
from karu_contrib.sharing import can_access_shared

edit_document = Ability(lambda user, doc: can_access_shared(user, doc, role="editor"))
```

Owners (matching `getattr(resource, owner_attr)`, default `"user_id"`) are always allowed; guests
(`user is None`) are always denied.

## Testing

Use `fake_sharing` to swap the database backend with an isolated in-memory store, and
`contract_sharing` to verify custom `ShareManager` setups:

```python
from karu_contrib.sharing import grant
from karu_contrib.sharing.testing import fake_sharing


async def test_sharing_flow(client):
    with fake_sharing(client) as shares:
        await grant(("document", 1), "alice", "editor")
        shares.assert_shared(("document", 1), "alice", role="viewer")
        shares.assert_share_count(1)
```

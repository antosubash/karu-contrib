"""CSV export and import helpers for ``karu_contrib.newsletter`` subscribers."""

from __future__ import annotations

import csv
import io
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import sqlalchemy as sa
from karu import dates, db
from karu.db import UniqueViolationError

from karu_contrib.newsletter.lists import add_subscriber_to_lists, resolve_list_ids
from karu_contrib.newsletter.models import Subscriber

__all__ = ["ImportReport", "csv_safe", "export_subscribers_csv", "import_subscribers_csv"]

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")
_MAX_IMPORT_BYTES = 5 * 1024 * 1024  # 5 MiB
_MAX_IMPORT_ROWS = 10_000


def csv_safe(value: str) -> str:
    """Prefix spreadsheet formula triggers so exported CSV cells cannot execute formulas."""
    if not value:
        return value
    stripped = value.lstrip(" \t\r\n")
    if value[0] in _FORMULA_PREFIXES or (stripped and stripped[0] in ("=", "+", "-", "@")):
        return f"'{value}"
    return value


def export_subscribers_csv(
    subscribers: Sequence[Subscriber],
    lists_by_subscriber: Mapping[int, Sequence[str]] | None = None,
) -> bytes:
    """Serialize ``subscribers`` into a UTF-8 CSV document with formula-injection protection."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["email", "name", "status", "lists", "tags", "source", "confirmed_at", "created_at"]
    )
    list_map = lists_by_subscriber or {}
    for sub in subscribers:
        slugs = ",".join(list_map.get(sub.id, ()))
        tags_str = ",".join(sub.tags or ())
        writer.writerow(
            [
                csv_safe(sub.email),
                csv_safe(sub.name),
                sub.status,
                csv_safe(slugs),
                csv_safe(tags_str),
                csv_safe(sub.source),
                sub.confirmed_at.isoformat() if sub.confirmed_at else "",
                sub.created_at.isoformat() if sub.created_at else "",
            ]
        )
    return buf.getvalue().encode("utf-8")


@dataclass(frozen=True, slots=True)
class ImportReport:
    """Summary returned by ``import_subscribers_csv``."""

    imported: int
    updated: int
    skipped: int
    errors: tuple[str, ...]


async def import_subscribers_csv(
    raw: bytes | str,
    *,
    default_status: str = "confirmed",
    list_ids: Sequence[int] | None = None,
    max_rows: int = _MAX_IMPORT_ROWS,
) -> ImportReport:
    """Import subscribers from CSV text or bytes.

    Accepts a header row with ``email`` (required) and optional ``name``, ``status``,
    ``lists`` (comma-separated list slugs), ``tags`` (comma-separated tags), and ``source``.
    Invalid rows are recorded in ``errors`` without aborting the rest of the import.
    """
    from karu_contrib.newsletter.engine import clean_address, hash_token
    from karu_contrib.newsletter.segments import parse_tags_csv

    if default_status not in ("confirmed", "pending"):
        raise ValueError(
            f"default_status must be 'confirmed' or 'pending', got {default_status!r}."
        )

    if isinstance(raw, bytes):
        if len(raw) > _MAX_IMPORT_BYTES:
            raise ValueError("CSV file exceeds the 5 MiB size limit.")
        text = raw.decode("utf-8-sig", errors="replace")
    else:
        if len(raw.encode("utf-8")) > _MAX_IMPORT_BYTES:
            raise ValueError("CSV input exceeds the 5 MiB size limit.")
        text = raw.lstrip("\ufeff")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return ImportReport(0, 0, 0, ("CSV is empty or missing a header row.",))

    field_map = {name.strip().lower(): name for name in reader.fieldnames if name}
    email_col = field_map.get("email")
    if email_col is None:
        return ImportReport(0, 0, 0, ("CSV header must include an 'email' column.",))
    name_col = field_map.get("name")
    status_col = field_map.get("status")
    lists_col = field_map.get("lists")
    tags_col = field_map.get("tags")
    source_col = field_map.get("source")

    base_list_ids = list(list_ids) if list_ids is not None else await resolve_list_ids(None)
    imported = 0
    updated = 0
    skipped = 0
    errors: list[str] = []
    now = dates.now()

    for row_num, row in enumerate(reader, start=2):
        if row_num - 1 > max_rows:
            errors.append(f"Stopped after {max_rows} rows.")
            break
        raw_email = (row.get(email_col) or "").strip()
        if not raw_email:
            skipped += 1
            continue
        try:
            clean = clean_address(raw_email)
        except ValueError:
            errors.append(f"Row {row_num}: invalid email {raw_email!r}.")
            skipped += 1
            continue

        name = (row.get(name_col) or "").replace("\x00", "").strip()[:160] if name_col else ""
        row_status = (row.get(status_col) or "").strip().lower() if status_col else ""
        target_status = row_status if row_status in ("confirmed", "pending") else default_status
        row_tags = parse_tags_csv(row.get(tags_col) or "") if tags_col else []
        row_source = (
            (row.get(source_col) or "").replace("\x00", "").strip()[:160] if source_col else ""
        )

        row_list_ids = list(base_list_ids)
        if lists_col and (raw_lists := (row.get(lists_col) or "").strip()):
            slugs = [s.strip() for s in raw_lists.split(",") if s.strip()]
            resolved = await resolve_list_ids(slugs)
            row_list_ids = list(dict.fromkeys([*row_list_ids, *resolved]))

        sub_id: int | None = None
        try:
            async with db.session() as session:
                existing = (
                    await session.scalars(sa.select(Subscriber).where(Subscriber.email == clean))
                ).first()
                if existing is None:
                    sub = Subscriber(
                        email=clean,
                        name=name,
                        status=target_status,
                        token_hash=hash_token(secrets.token_urlsafe(32)),
                        confirmed_at=now if target_status == "confirmed" else None,
                        tags=row_tags,
                        source=row_source or "csv_import",
                    )
                    session.add(sub)
                    await session.flush()
                    sub_id = sub.id
                    imported += 1
                else:
                    changed = False
                    if name and name != existing.name:
                        existing.name = name
                        changed = True
                    if row_tags:
                        merged_tags = list(dict.fromkeys([*(existing.tags or []), *row_tags]))[:32]
                        if merged_tags != list(existing.tags or []):
                            existing.tags = merged_tags
                            changed = True
                    if row_source and not existing.source:
                        existing.source = row_source
                        changed = True
                    if existing.status == "pending" and target_status == "confirmed":
                        existing.status = "confirmed"
                        existing.confirmed_at = existing.confirmed_at or now
                        changed = True
                    if changed:
                        await session.flush()
                        updated += 1
                    else:
                        skipped += 1
                    sub_id = existing.id
        except UniqueViolationError:
            skipped += 1

        if sub_id is not None and row_list_ids:
            await add_subscriber_to_lists(sub_id, row_list_ids)

    return ImportReport(
        imported=imported,
        updated=updated,
        skipped=skipped,
        errors=tuple(errors[:100]),
    )

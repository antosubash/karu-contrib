"""RSS 2.0 and Atom 1.0 feed renderers for the public newsletter archive."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from email.utils import format_datetime
from xml.etree import ElementTree as ET

from karu_contrib.newsletter.models import NewsletterIssue

__all__ = ["render_atom_feed", "render_rss_feed"]


def render_rss_feed(
    issues: Sequence[NewsletterIssue],
    *,
    site_name: str,
    archive_url: str,
    issue_url_fn: Callable[[str], str],
) -> bytes:
    """Render sent public ``issues`` as an RSS 2.0 XML document."""
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = site_name
    ET.SubElement(channel, "link").text = archive_url
    ET.SubElement(channel, "description").text = f"{site_name} newsletter archive"

    for issue in issues:
        item = ET.SubElement(channel, "item")
        link = issue_url_fn(issue.slug)
        ET.SubElement(item, "title").text = issue.subject
        ET.SubElement(item, "link").text = link
        ET.SubElement(item, "guid").text = link
        if issue.preview_text:
            ET.SubElement(item, "description").text = issue.preview_text
        if issue.sent_at is not None:
            ET.SubElement(item, "pubDate").text = format_datetime(issue.sent_at)

    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="utf-8")


def render_atom_feed(
    issues: Sequence[NewsletterIssue],
    *,
    site_name: str,
    archive_url: str,
    feed_url: str,
    issue_url_fn: Callable[[str], str],
) -> bytes:
    """Render sent public ``issues`` as an Atom 1.0 XML document."""
    ns = "http://www.w3.org/2005/Atom"
    feed = ET.Element(f"{{{ns}}}feed")
    ET.SubElement(feed, f"{{{ns}}}title").text = site_name
    ET.SubElement(feed, f"{{{ns}}}id").text = archive_url
    ET.SubElement(feed, f"{{{ns}}}link", {"href": archive_url, "rel": "alternate"})
    ET.SubElement(feed, f"{{{ns}}}link", {"href": feed_url, "rel": "self"})

    updated = next((i.sent_at for i in issues if i.sent_at is not None), None)
    if updated is not None:
        ET.SubElement(feed, f"{{{ns}}}updated").text = updated.isoformat()

    for issue in issues:
        entry = ET.SubElement(feed, f"{{{ns}}}entry")
        link = issue_url_fn(issue.slug)
        ET.SubElement(entry, f"{{{ns}}}title").text = issue.subject
        ET.SubElement(entry, f"{{{ns}}}id").text = link
        ET.SubElement(entry, f"{{{ns}}}link", {"href": link, "rel": "alternate"})
        if issue.sent_at is not None:
            ET.SubElement(entry, f"{{{ns}}}updated").text = issue.sent_at.isoformat()
        if issue.preview_text:
            ET.SubElement(entry, f"{{{ns}}}summary").text = issue.preview_text

    ET.register_namespace("", ns)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(feed, encoding="utf-8")

# Changelog

All notable changes to `karu-contrib` are documented in this file.

## [Unreleased]

- **analytics:** new `karu_contrib.analytics` module (`karu-contrib[analytics]`) providing self-hosted, privacy-first page-visit analytics (views, cookieless daily unique visitors, top pages/routes, referrers, UTM campaigns, devices/browsers/OS/locales, bot and noise-path filtering) and long-term operational analytics (HTTP routes, queue jobs, scheduled tasks, workflows, auth events, authenticated DAU/WAU/MAU, AI usage, and custom `await analytics.track(...)` events), backed by a bounded per-`App` buffer, multi-resolution SQLite/PostgreSQL rollups, mobile-first SVG dashboard at `/analytics`, live `karu.settings` configuration, optional `karu_contrib.admin` summary pages (`analytics_admin_pages()`), CLI commands (`analytics:prune`, `analytics:clear`, `analytics:summary`), and test assertion helpers (`karu_contrib.analytics.testing`).
- **admin:** the menu has groups and icons now. It is a bar at the bottom of a phone, whose "More" opens the whole menu, a rail of icons on a tablet and a sidebar on a desktop. "Sign out" is in the menu, next to the name of the account. `AdminPages` takes `group=` and `icon=` for its place in it. Templates that used `has_workflows`, `has_features`, `has_settings`, `has_audit`, `builder_path` or `studio_path` of the layout don't get them any more.
- **admin:** the overview, the lists and the forms have the new design. A list on a phone has one row for each record, whose name opens it, in place of a card with an "Open" button at the end. The name is the first column on larger screens too. Save and Cancel stay at the bottom of the screen on a phone. The overview shows the tasks that run next, and no longer has the sections "Resources", which is "Records" now, and "The app".
- **teams:** the pages where members use their teams have the new design. Your app's links, "Teams" and "Log out" are in a bar at the bottom of a phone, a rail on a tablet and a sidebar on a desktop. A row of the lists leads to its team or member as a whole, and the pages of an invitation look like a login page. A copy of `_menu.html` in your app still works, above the page. A copy of `layout.html` keeps its own frame, and so it needs a change: `teams-body`, `teams-top` and `teams-skip` are no longer styled by `teams.css`. Copy the new file, or extend your app's layout as the guide shows.
- **admin:** a part of `admin.css` is in `frame.css` now. A copy of `page.html` in your app needs `<link rel="stylesheet" href="{{ vendor_asset('admin_frame', 'frame.css') }}">` before the one of `admin.css`.

## [0.0.1] - 2027-01-01

- Initial `karu-contrib` package consolidating `admin`, `content`, `ml`, `monitor`, `pages`, and `teams` under the `karu_contrib.*` namespace with per-module optional extras.

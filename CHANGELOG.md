# Changelog

All notable changes to `karu-contrib` are documented in this file.

## [Unreleased]

## [0.0.1] - 2027-01-01

- Initial `karu-contrib` package consolidating `admin`, `content`, `ml`, `monitor`, `pages`, and `teams` under the `karu_contrib.*` namespace with per-module optional extras.
- **admin:** the menu has groups and icons now. It is a bar at the bottom of a phone, whose "More" opens the whole menu, a rail of icons on a tablet and a sidebar on a desktop. "Sign out" is in the menu, next to the name of the account. `AdminPages` takes `group=` and `icon=` for its place in it. Templates that used `has_workflows`, `has_features`, `has_settings`, `has_audit`, `builder_path` or `studio_path` of the layout don't get them any more.

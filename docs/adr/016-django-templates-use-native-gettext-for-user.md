# ADR-016: Django templates use native gettext for user-facing literals

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

Django-rendered user-facing template literals are routed through Django's native
gettext template tags and the platform-owned English catalog. Shifter adopts the
minimum i18n infrastructure needed for template analysis and future catalog
growth: `LocaleMiddleware` sits between session and common middleware,
`LOCALE_PATHS` points at `shifter/shifter_platform/locale`, templates use `{%
trans %}` / `{% blocktrans %}`, and portal image builds compile message catalogs
before static collection so runtime container startup does not rebuild immutable
artifacts. English remains the only catalog for now; URL locale prefixes,
locale-switching UX, translator workflow, RTL support, and locale-aware
formatting are explicitly out of scope until a separate requirement adopts them.

## Rules

### ADR-016-R1

Django templates with user-facing literals load `i18n` and wrap literal text or
translatable attributes with Django-native `{% trans %}` / `{% blocktrans %}`.
Custom translation helpers, JSON catalogs, frontend i18n abstractions, and
SonarCloud false-positive scoping are not substitutes for the template
convention.

### ADR-016-R2

The platform keeps `LocaleMiddleware` after `SessionMiddleware` and before
`CommonMiddleware`, and keeps `LOCALE_PATHS` pinned to the repo-owned platform
locale directory. `i18n_patterns` is not used unless a future ADR explicitly
accepts URL-shape changes.

### ADR-016-R3

Portal image builds compile Django message catalogs before static collection so
runtime `.mo` files and static assets are present without committing generated
binaries or rebuilding them at container startup.

## Enforcement

- tests
- sonarcloud
- agent-policy

## Evidence

- `shifter/shifter_platform/config/settings.py`
- `shifter/shifter_platform/Dockerfile`
- `shifter/shifter_platform/entrypoint.sh`
- `shifter/shifter_platform/locale/en/LC_MESSAGES/django.po`
- `shifter/shifter_platform/tests/config/test_i18n_configuration.py`
- `shifter/shifter_platform/templates`

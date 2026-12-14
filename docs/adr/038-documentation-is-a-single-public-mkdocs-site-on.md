# ADR-038: Documentation is a single public mkdocs site on GitHub Pages

## Status

Accepted.

## Scope

`repository`

## Decision

Shifter documentation is authored as Markdown under top-level docs/ and
published as one public mkdocs (Material) site on GitHub Pages. There is no
second docs system. The in-app login-gated Django documentation app is retired,
and its product/user docs move onto the same site.

Active internal design notes
and machine registries stay in the repository but are kept off the published
site. Wholly retired or superseded design records are removed from
docs/architecture/ and docs/design/; Git history and owning issues preserve
them. The repository keeps no deprecated-documentation tree and no scratch notes
or plans directories; Git history and owning issues preserve them. Doc
relocations preserve content verbatim.

## Rules

### ADR-038-R1

Documentation is authored as Markdown under top-level docs/ and published as a
single public mkdocs Material site on GitHub Pages (.github/workflows/docs.yml).
A parallel docs system must not be reintroduced; the in-app Django documentation
app is retired rather than maintained alongside the site.

### ADR-038-R2

Active internal design notes (docs/architecture/\*preflight\*.md, \*-adr.md) and
machine registries (docs/adr/\*.yaml) stay in the repository. mkdocs
exclude_docs excludes them from the published site. Wholly retired or superseded
design records are removed from docs/architecture/ and docs/design/. Deprecated
documentation and scratch notes and plans are removed, not retained in a
separate tree. Every published page is reachable from nav, and the site builds
under `mkdocs build --strict`.

### ADR-038-R3

Documentation relocations preserve content verbatim (git mv); doc bodies are not
regenerated or rewritten as part of a move.

## Enforcement

- ci

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/1591`
- `mkdocs.yml`
- `.github/workflows/docs.yml`
- `docs/index.md`

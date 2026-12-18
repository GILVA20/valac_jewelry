---
name: admin-experience-consolidation
description: Use when planning or implementing a unified VALAC Joyas admin experience across Flask-Admin, Jinja dashboards, and React SPAs.
---

# VALAC Admin Experience Consolidation

Use this skill when connecting or restyling the separate VALAC admin tools. The goal is one coherent admin experience, not a rushed rewrite of every application into one codebase.

## Start with an inventory

Before editing, verify current routes, templates, frontend build outputs, authentication checks, data clients, and tests. The current integration points include:

- Flask-Admin at `/admin/`
- VALAC Studio at `/admin/studio`
- Cobranza at `/admin/cobranza`
- Diamond imports at `/admin/envios`
- Instagram content at `/admin/contenido`

These are registered in `valac_jewelry/__init__.py`; routes and implementations may change, so re-check the repository instead of relying on this list alone.

## Preserve boundaries while unifying the UI

- Keep existing URLs, API contracts, business logic, and data ownership unless a separately reviewed change requires otherwise.
- Share the admin navigation, page shell, typography, spacing, and design tokens; do not merge unrelated schemas or duplicate privileged clients just to make the apps look connected.
- Review each route's authorization behavior. Some dashboards verify `current_user.is_admin`, while others currently use `login_required`; do not assume these checks are equivalent.
- Treat the storefront as the visual source of truth. Current examples in `valac_jewelry/templates/base.html` are `#f7f7f7`, `#424242`, and `#d5a300`; compare other storefront stylesheets before declaring canonical tokens.
- Migrate the server-rendered Jinja shells before restyling independently built React SPAs. Keep each frontend build isolated and map its local tokens to the shared design tokens.

## Safe delivery sequence

1. Map routes, auth, data boundaries, build commands, and test coverage; record discrepancies and decisions.
2. Prototype the shared `/admin/` landing page and navigation locally without removing existing links or routes.
3. Extract and apply shared tokens/shell to Jinja dashboards, then migrate each SPA in a separate, reviewable step.
4. Verify login/authorization, deep links, APIs, responsive layouts, and each frontend build/test suite locally.
5. Validate in a non-production preview or staging environment. Never change production directly; require explicit approval for deployment.

## Learnings

- Studio builds into `static/studio` with `emptyOutDir: false`, leaving old bundles behind. Heroku does not run Node, so commit only the `.js` and `.css` bundles referenced by `static/studio/index.html`; exclude old untracked bundles.

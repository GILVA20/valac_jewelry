# VALAC admin experience: phased migration

## Goal

Give the existing admin tools one formal entry point, consistent navigation, and a shared visual language based on the storefront. Unify the experience without merging separate applications, database schemas, APIs, or business rules as a shortcut.

## Current inventory

| Area | Entry point | Current implementation |
|---|---|---|
| Store administration | `/admin/` | Flask-Admin views for catalog, bulk upload, orders, sales, payments, reports, analytics, coupons, reviews, and promotions |
| VALAC Studio | `/admin/studio/` | React SPA served by Flask |
| VALAC Cobranza | `/admin/cobranza/` | React SPA served by Flask; consumes its existing Supabase schema |
| Diamond imports | `/admin/envios/` | Flask/Jinja dashboard; owns the `imports` schema and document workflow |
| Instagram content | `/admin/contenido/` | Flask/Jinja dashboard; separate package and services |

The storefront currently uses `#d5a300` gold, `#424242` text, and `#f7f7f7` background in `valac_jewelry/templates/base.html`. Admin styling should use these as shared starting tokens, with admin-only CSS so the storefront is unaffected.

Do not combine the tools' data stores as part of a visual migration. Cobranza and imports have distinct schemas and access patterns; Studio and content also have separate service boundaries.

## Stages

### Stage 1 — Admin entry point and access safety (implemented locally)

- Replace the crowded Flask-Admin landing page with grouped links for store operations and internal tools.
- Use a responsive admin-only stylesheet based on storefront colors.
- Keep existing routes and business logic unchanged.
- Require an authenticated admin for the new portal.
- Stop logging submitted credentials, compare credentials with `hmac.compare_digest`, reject unconfigured credentials, and allow only same-host login redirects.
- Sales, payments, and reports were example views without templates or live data; show their integration as pending instead of fictional numbers. A payment POST now explicitly reports that nothing was recorded.

Verification: `tests/test_admin_experience.py` and the complete local pytest suite.

### Stage 2 — Jinja dashboard shells (implemented locally)

- Share the workspace header styles and cross-tool links in imports and Instagram content; each dashboard retains its own section navigation and CSRF behavior.
- Align the imports and content backgrounds, text, and accents with the store palette while preserving semantic status colors.
- Compile content dashboard Tailwind locally instead of relying on the runtime CDN: `npm run build-css-estudio` after installing the root lockfile dependencies.
- No routes, document handling, jobs, or Supabase access were migrated.

### Stage 3 — React application shells (partially implemented locally)

- Studio uses store colors and links back to the admin. Build its Flask-served bundle with `npm ci` and `npm run build` in `valacstudio/`.
- Cobranza remains unchanged: this clone contains the generated SPA but not its source. Restore the corresponding source repository and its build workflow before modifying the theme or navigation; do not patch generated HTML as the source of truth.
- The Studio API, Cobranza API, Supabase clients, and business rules are unchanged.

### Stage 4 — End-to-end access and regression review

- The portal, imports, and content check both authentication and `is_admin`. Existing Studio and Cobranza SPA endpoints and `/api/cobranza/recibo` use `login_required` without a separate `is_admin` check. The current login model exposes only the admin user, but hardening every endpoint and a complete API authorization matrix are held for separate review.
- Run the Python suite and each changed SPA's lint/build/test commands.
- Check that storefront pages and public URLs have no visual or route regressions.
- Local screenshots use an isolated loopback preview, mocked empty store data, imports demo fixtures, blocked external API calls, and no mutations. Cobranza cannot load actual account data in that preview.

### Stage 5 — Preview and release gate

- Review the finished experience locally first.
- Deploy to a non-production preview only with explicit approval and verify it there.
- Production changes require separate explicit authorization. Do not push, deploy, migrate databases, alter storage, or change production configuration as part of local implementation.

## Current boundary

Stages 1–2 and the Studio part of Stage 3 are implemented on `feat/admin-experience-consolidation`. Cobranza source restoration, API/data integration for sales/payments/reports, complete API authorization review, and staging/production approvals remain open. No production service, database, storage bucket, or deployment was changed.

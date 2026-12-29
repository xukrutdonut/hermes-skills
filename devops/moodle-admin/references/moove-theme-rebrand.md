# Moove theme rebrand — corporate palette workflow

Applies when re-theming a Moodle Moove site with a new corporate
identity (logo, favicon, navbar, footer, accent colors). Verified on
opopuntos.com (Moodle 5.3, Hostinger shared hosting, SSH alias
`hostinger`, docroot `~/domains/<domain>/public_html`).

## Where theme settings live

- `config_plugins` table, `plugin='theme_moove'`:
  - `brandcolor` — primary palette color (navbar, buttons, links).
  - `secondarymenucolor` — secondary navigation background.
  - `scss` — custom SCSS appended AFTER the theme's own SCSS. Use this
    for every override; never edit files under `theme/moove/scss/`
    (overwritten on theme upgrade).
- Logo/favicon are stored via the Moodle file storage API (files table,
  component `theme_moove`, fileareas `logo`/`favicon`, itemid 0,
  contextid 1). The pluginfile URL carries the theme revision as a
  cache-buster: `/pluginfile.php/1/theme_moove/favicon/<themerev>/favicon.ico`.

## Applying the palette

1. Set `brandcolor`/`secondarymenucolor` with `set_config()`.
2. Append overrides to `theme_moove/scss` with an idempotent guard —
   the marker must be a unique fragment of the new block (e.g. a
   selector) so re-runs neither duplicate nor skip a failed run:

   ```php
   $scss = $DB->get_field('config_plugins','value',['plugin'=>'theme_moove','name'=>'scss']);
   if (strpos($scss, '<unique-marker>') !== false) { echo "already applied\n"; exit; }
   $DB->set_field('config_plugins','value', $scss.$add, ['plugin'=>'theme_moove','name'=>'scss']);
   purge_all_caches();
   theme_reset_all_caches();   // bumps themerev -> forces recompile
   echo theme_get_revision();
   ```

3. Navbar/menu: the theme sets `.moremenu .nav-link.active` to
   `background-color:#f8f9fa`, which makes white text invisible on a
   dark navbar. Overlay semi-transparent white instead
   (`rgba(255,255,255,0.16) !important`, keep `color:#fff`) and mark
   the active link with an accent `border-bottom`.

## Specificity: read the compiled CSS before writing overrides

Moove frontpage selectors carry two ids (see SKILL.md pitfall 2). The
loop that works:

1. Fetch the compiled CSS (`/theme/styles.php/moove/<rev>/all`).
2. Grep for the element's class and read the FULL winning selector.
3. Count ids/classes; write an override that exceeds it (add one more
   class the element already carries, e.g. `.h-100`) with `!important`.
   Include both the scoped and unscoped variants when the scope is
   login-state dependent (`#page-site-index.notloggedin …` and
   `#page-site-index …`).
4. Re-fetch the CSS and confirm the new rule is present.
5. Verify in a real browser with `getComputedStyle` — compare
   `backgroundColor`/`boxShadow` rgb values against the palette, not
   screenshots.

## Logo and favicon regeneration

- **Logo**: download the current PNG, analyze color regions (badge vs
  text), remap with PIL: preserve white/near-white, map old brand blue
  → new primary, map accent → new accent. Generate both variants
  (new-color badge and inverted) and let the user choose BEFORE
  uploading — the badge must contrast against the navbar (a same-color
  badge disappears into it).
- **Favicon**: draw at multiple sizes (16/32/48). PIL's ICO writer
  emits single-frame files only — build the ICO manually with
  `struct.pack` (ICONDIR header + one ICONDIRENTRY per frame + PNG
  payload per frame).
- **Verify geometry with pixel analysis, not by eye**: compute the
  centroid of the accent-color pixels per frame and compare to the
  frame center. A centroid offset of −0.5 px is a pixel-index artifact
  (pixel centers sit at half-integer coordinates), not a real shift.
- If the user reports the favicon looks wrong but pixel analysis says
  it is correct, the browser is serving a cached copy: confirm the
  server-side file (size + md5 via the current pluginfile URL) and tell
  the user to hard-refresh. Favicons are cached aggressively and
  survive normal reloads even when the URL changes.

## Footer credit removal

Delete the ENTIRE `<div class="madeby">…</div>` block from
`footer.mustache` (sed range delete `/madeby/,/<\/div>/d`) after
backing the file up. Deleting only the link leaves orphaned "This theme
was developed by" text. Verify with `grep -c` on the rendered HTML
(expect 0 for both the vendor name and the wrapper class).

## Known-good example: opopuntos.com "Paleta A (Indigo & Amber)"

- Indigo `#4338CA` (brand/primary), dark indigo `#312E81` (secondary
  menu, stat card 2), amber `#F59E0B` (accent, logo badge, favicon
  background), very dark indigo `#1E1B4B` (footer).
- Favicon spec: amber background, white ring (donut), indigo dot
  CENTERED (user rejected a side-placed dot and an indigo-on-indigo
  donut with no visible dot).
- Frontpage stat cards ("Trusted by …"): card 1 indigo `#4338CA`,
  card 2 dark indigo `#312E81`, box-shadow `0 6px 0 rgba(<card color>,
  0.65)` to match the theme's shadow shape.

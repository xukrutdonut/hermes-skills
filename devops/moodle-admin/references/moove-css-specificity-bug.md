# Moove Theme CSS Specificity Bug — Frontpage Course Cards

## Affected versions

- Theme: Moove (tested on Moodle 4.5.2, Moove latest as of Oct 2026)
- Likely affects earlier Moodle 4.x versions with the same Moove release.

## Symptoms

On mobile devices (viewport ≤ 767px), the course cards on the
frontpage appear crushed to ~33% of the screen width instead of
stacking full-width. This causes visual breakage, wasted space, and
possibly horizontal scroll.

## Root cause

The Moove theme CSS contains two conflicting rules for the same
element. Both use `!important`, so standard source-order cascade
rules do not apply — specificity decides the winner.

### Rule 1 (base — no media query, always active)

```css
.pagelayout-frontpage .card.dashboard-card,
.pagelayout-coursecategory .card.dashboard-card {
    margin: 1rem;
    width: calc(33.33% - 2rem) !important;
    max-width: calc(33.33% - 2rem) !important;
}
```

Specificity: `.pagelayout-frontpage` (0,1,0) + `.card.dashboard-card`
(0,2,0) = **(0,3,0)** — wait, more precisely:
- `.pagelayout-frontpage` = 1 class
- `.card.dashboard-card` = 2 classes (`.card` + `.dashboard-card`)
- Total: 3 classes = **(0,3,0)**

### Rule 2 (mobile media query — max-width: 767.98px)

```css
@media (max-width: 767.98px) {
    .pagelayout-frontpage .dashboard-card,
    .pagelayout-coursecategory .dashboard-card {
        width: 100% !important;
        max-width: 100% !important;
        margin: 1rem 0 !important;
    }
}
```

Specificity:
- `.pagelayout-frontpage` = 1 class
- `.dashboard-card` = 1 class
- Total: 2 classes = **(0,2,0)**

### Why Rule 1 wins on mobile

Both rules carry `!important`. When `!important` is present on both,
the cascade falls back to specificity. `@media` queries do NOT add
specificity. Rule 1 (0,3,0) > Rule 2 (0,2,0), so Rule 1 wins on ALL
viewport sizes, including mobile. The 33% width is applied even on
a 375px iPhone screen.

## HTML structure (for context)

```html
<body id="page-site-index" class="limitedwidth ... pagelayout-frontpage ...">
  ...
  <div id="frontpage-available-course-list">
    <h2>Cursos disponibles</h2>
    <div class="courses frontpage-course-list-all row row-cols-1 row-cols-sm-2 row-cols-lg-4 g-1">
      <div class="card dashboard-card " role="listitem" data-course-id="27">
        <div class="card-img dashboard-card-img" style="background-image: url(...)">
        ...
      </div>
      <div class="card dashboard-card " ...>...</div>
      ...
    </div>
  </div>
```

The Bootstrap `row-cols-1` class already handles mobile stacking at
the grid level, but the Moove `!important` width override fights it
and forces 33% width.

## Fix

Add to Moove's custom SCSS field (Admin > Appearance > Themes >
Moove > Advanced settings > Raw SCSS):

```scss
@media (max-width: 767.98px) {
    .pagelayout-frontpage .card.dashboard-card,
    .pagelayout-coursecategory .card.dashboard-card {
        width: 100% !important;
        max-width: 100% !important;
        margin: 1rem 0 !important;
        -webkit-box-shadow: none !important;
        box-shadow: none !important;
    }
}
```

This matches Rule 1's selector exactly (`.card.dashboard-card` =
same specificity) but lives inside the media query, so it wins on
mobile by source order among equal-specificity `!important` rules.

After saving, purge Moodle caches:
  Admin > Development > Purge caches
  (or `php admin/cli/purge_caches.php`)

## How to diagnose (static CSS analysis)

```bash
# 1. Fetch HTML and CSS
curl -sL --resolve moodle.neuropedialab.org:443:185.77.97.108 \
  https://moodle.neuropedialab.org/ > page.html

CSS_URL=$(grep -oP 'href="([^"]*styles\.php[^"]*)"' page.html | head -1 \
  | grep -oP 'https://[^"]*')
curl -sL --resolve moodle.neuropedialab.org:443:185.77.97.108 \
  "$CSS_URL" > theme.css

# 2. Find the conflicting rules
cat theme.css | tr '}' '\n' | grep -P 'pagelayout-frontpage.*dashboard-card'
# Output shows:
#   .pagelayout-frontpage .card.dashboard-card → width:calc(33.33% - 2rem)!important
#   @media (max-width:767.98px){.pagelayout-frontpage .dashboard-card → width:100%!important

# 3. Confirm the HTML element has both classes
grep -oP 'class="card dashboard-card[^"]*"' page.html | head -3
# Output: class="card dashboard-card "
```

The key diagnostic signal: the base rule selector has MORE classes
than the media-query override selector, and both use `!important`.
That's the specificity trap.
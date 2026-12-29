# Showing a plugin chart to visitors who are not logged in

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


`require_login()` + `require_capability()` is the wrong gate when a report must be
public. Give the plugin an explicit allowlist setting instead of loosening the
capability (the guest role usually has the capability set to PREVENT anyway):

```php
function myplugin_is_public_course(int $courseid): bool {
    // config text like "23,24"; also refuses hidden courses, since even the
    // course name would leak through the chart title.
}

$canview = isloggedin() && !isguestuser()
    && has_capability('block/x:viewpages', $context);
if (!$canview && !myplugin_is_public_course($course->id)) {
    require_login($course->id);          // normal path unchanged
    require_capability('block/x:viewpages', $context);
}
```

Safe only because the payload is 100% aggregated (counts, no names): check that
before publishing, `grep -c '@' ` on the rendered page and inspect the JSON keys.

**Theme trap:** Boost-based themes (moove here) use a separate `frontpage.mustache`
for anonymous visitors, and that template does not render `side-pre` blocks at all
(`drawers.mustache` does, for logged-in users). A block can therefore never appear
on the public front page — no capability change fixes it. The reliable spot is a
**label** in the site course's front page section (`frontpage_section1()`), created
with `course/modlib.php:add_moduleinfo()`:

```php
$mi = (object)['modulename' => 'label', 'module' => $DB->get_field('modules','id',['name'=>'label']),
    'course' => SITEID, 'section' => 1, 'visible' => 1, 'visibleoncoursepage' => 1,
    'name' => 'Estudiantes activos', 'intro' => '<iframe ...>', 'introformat' => FORMAT_HTML,
    'cmidnumber' => '', 'groupmode' => 0, 'groupingid' => 0];
$mi = add_moduleinfo($mi, $site);
```

Two traps there: use **host-relative** iframe `src` (`/blocks/x/page.php?id=24`), never
`$CFG->wwwroot`, because the configured wwwroot may be a domain that does not serve
the site; and a label's HTML lives in the **modinfo cache**, so after editing it in
SQL you must `purge_all_caches()` + `rebuild_course_cache(SITEID, true)` or the old
markup keeps being served.

Verification without a session: `curl` the page with no cookie jar and require 200
plus the payload, then `curl` a non-listed course and require a redirect to
`/login/index.php`. In a browser, an anonymous window shows `Acceder` in the header —
that is the cheap way to prove the test really is unauthenticated.


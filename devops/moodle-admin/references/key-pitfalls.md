# Key pitfalls

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


1. **DNS resolution to local proxy** — Moodle sites behind a reverse
   proxy (NPM, Cloudflare) may resolve locally to the proxy IP, which
   returns 502 if the backend is unreachable from the proxy. Use
   `dig +short <domain> @8.8.8.8` to get the real public IP and
   `curl --resolve` to fetch directly.
2. **CSS specificity beats source order with !important** — A base
   rule with `!important` and higher specificity than a media-query
   override will win on ALL viewport sizes. The fix is to match
   specificity in the override, not to add more `!important` layers.
   Two Moove traps on top of that:
   - **Frontpage rules carry TWO ids.** Moove's frontpage SCSS nests
     rules under the body-class scope, so the compiled selector is
     e.g. `#page-site-index.notloggedin #numbers .user-rating-box-area
     .rate-box.bg-primary` = (2,4,0) with `!important`. An override
     written from the DOM alone (`#numbers .rate-box.bg-primary`,
     (1,3,0)) loses even though it appears later in the cascade.
     Before writing any override, grep the compiled CSS for the real
     winning selector, count its ids, and exceed it by adding one more
     class the element already carries (e.g. `.h-100` on the card).
   - **`!important` beats non-`!important` regardless of specificity.**
     A theme rule without `!important` loses to any important override,
     so sibling elements can look fixed (theme rule not important) while
     the ones whose theme rule IS important stay themed — a half-fixed
     section is the signature of this asymmetry, not of a cache problem.
3. **Browser tools may not be available** — When the browser harness
   cannot connect, static CSS analysis via curl + grep is a viable
   alternative for diagnosing responsiveness bugs. Download the HTML
   and the combined CSS file, then analyze selectors and specificity
   programmatically.
4. **Cache after SCSS changes — `purge_all_caches()` is NOT enough.**
   Editing `theme_<x>/scss` in the DB does not by itself invalidate the
   compiled stylesheet. `theme/styles.php` serves CSS keyed by
   `$CFG->themerev`, so you must bump it explicitly before purging:

   ```php
   theme_reset_all_caches();   // increments themerev -> forces recompile
   purge_all_caches();
   echo get_config('core', 'themerev');   // must change between runs
   ```

   Symptom when you forget: the *previous* override is still in the served
   CSS (because an earlier config save happened to bump the revision) while
   the newest block is missing entirely — looks like "my SCSS was rejected"
   when in fact it was never recompiled. Diagnose by fetching the stylesheet
   and searching for a literal token from the new rule; if absent, it is a
   revision problem, not a syntax problem. Note the compiled CSS normalises
   values (`aspect-ratio: 555 / 320` becomes `aspect-ratio:1.734375/1`), so
   grep for the selector, not the literal value. Then reload the browser with
   `Page.reload ignoreCache=True` (the CSS URL carries a revision hash and
   normal reloads may keep the old file).

6. **Know which Moodle root your purge script loads.** On Hostinger
docroot `public_html` is a symlink into `<domain>/<moodledir>/public`, and a
helper like `~/purge_ag.php` that `require`s the wrong `config.php` path purges
the wrong (or no) install while still printing success. Always print
`$CFG->dirroot` + `$CFG->wwwroot` from the purge script and confirm dirroot is
the tree you are editing.
5. **limitedwidth body class** — Moodle 4.x adds `limitedwidth` to
   `<body>` which constrains `.main-inner` to `max-width:830px`. This
   is intentional for readability but can interact badly with custom
   content that assumes full width.
6. **`wwwroot` vs the hostname that actually answers** — the site can
   declare one `wwwroot` while a different hostname serves the same code
   (or the declared domain answers 502 because it resolves to a local
   proxy). Judge reachability by the hostname the generated links use, and
   say plainly which URL you verified; do not chase a 502 on the canonical
   domain as if it were the plugin's bug.
7. **`!!! Error leyendo/escribiendo en la base de datos !!!` hides the real
   cause.** The CLI message handler eats the exception; re-run the failing
   statement inside `try { ... } catch (Throwable $e) { echo $e->getMessage(),
   $e->debuginfo; }` — `dml_exception::$debuginfo` prints the SQL and the
   driver message (typically `Unknown column 'x' in 'SET'`). One bad column
   also aborts a whole batch of probe queries, so isolate each query in its
   own try/catch or the empty output looks like empty tables.
8. **Do not assume legacy columns exist.** Moodle 4/5 dropped or renamed what
   old code and notes still reference: `lesson_pages.pageorder` (lesson order
   is only `prevpageid`/`nextpageid` plus the head page's `prevpageid = 0`),
   `lesson.pages`/`firstpageid`, `quiz_slots.questionid` (use
   `question_references` + `question_bank_entries`), and `context.instance`
   (the column is `instanceid`). Never "repair" an order field that does not
   exist; probe `$DB->get_columns()` and walk the linked list instead.
9. **Question categories are not in the course context.** Every quiz module
   owns a `contextlevel = 70` context with its own `Por defecto en <quiz>`
   category, and reusable banks live wherever they were imported. An importer
   that resolves a category name in the course context finds nothing and still
   returns success — check the created quiz for `slots > 0` and
   `conpreg > 0`, and if slots are empty write the questions into the quiz's
   own category rather than retrying the import.
10. **Deletion is not done until cron runs.** After removing modules,
   `course_modules.deletioninprogress` stays non-zero and the course keeps
   listing them; run `php admin/cli/cron.php` and re-count before reporting
   the deletion as complete.
11. **Intra-section order is `course_sections.sequence`, never `cm.id`.**
   Ids follow creation order, so a course built by importing content shows
   resources before their lesson even when the visible order is correct —
   order the audit by walking `sequence`. A finding repeated once per section
   ("primer módulo no es lesson" ×9) is a defect in the auditor, not in the
   course: fix the query, re-run, and only then report green.
12. **`course_modules` has no `modname` column.** Filter module type with
   `JOIN {modules} m ON m.id = cm.module AND m.name = 'resource'`. A count
   that comes back 0 for a type that clearly exists is this join, not an
   empty course.
13. **Grade constants are globals, and the total scale is not derived.**
   `grade_category::AGGREGATE_MEAN` does not exist (the class exposes no
   constants) — use `GRADE_AGGREGATE_MEAN` from `lib/grade/constants.php`.
   Setting the aggregation does not re-scale the course total: set
   `grademax`/`grademin` on `grade_item::fetch_course_item($cid)` and call
   `grade_regrade_final_grades($cid)`, or the total keeps a stale maximum
   (`90` for nine quizzes of 10) while the individual items already read 10.
14. **`quiz.attempts = 0` means unlimited attempts.** For a one-shot themed
   quiz set `attempts = 1` explicitly; leaving it at 0 lets a student retake
   until the grade is perfect and silently invalidates the grade book.
15. **Verify visibility as the student, not as admin.** `get_fast_modinfo($cid,
   $userid)` returns the effective `uservisible` per module and section;
   `moodle/course:view` is false for the student archetype in Moodle 4/5
   (access comes from enrolment) — do not report it as broken access. Print
   the hidden-module list and confirm it holds only intended items (the
   question-bank `qbank` module, not a lesson).
16. **`enrol.status = 0` es HABILITADA.** `ENROL_INSTANCE_ENABLED = 0`; poner 1
   desactiva la instancia. Y `can_self_enrol()`/`is_self_enrol_available()`
   responden NO en CLI porque dependen del usuario en sesión: monta
   `\core\session\manager::set_user(get_complete_user_data('id', $uid))` antes de
   diagnosticar, o perseguirás un fallo de configuración que no existe.
17. **No renderices `course/view.php` desde CLI.** Muere en la comprobación de
   redirección («redirection not admitted»). Prueba el curso por piezas:
   `mod/<mod>/complete.php` con `$_GET`/`$_SERVER` falsos para los formularios y
   `$DB` para la estructura; la vista del estudiante, en el navegador real.
18. **Antes de difundir una URL, prueba que el host sirve la misma instancia.**
   Compara la huella del tema en `theme/styles.php/<theme>/<rev1>_<rev2>/…`
   entre los dos hostnames: misma revisión ⇒ mismo código y BD; distinta ⇒ son
   dos instalaciones y lo que creaste en una no está en la otra. Un 200 en el
   login no lo demuestra.
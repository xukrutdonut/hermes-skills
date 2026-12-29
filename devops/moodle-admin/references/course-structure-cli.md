# Course structure & content via PHP CLI

Depth for bulk course work on a live install: section names/summaries, lesson
pages, quizzes, duplicate modules, and the pre-publication audit (real module
order, grade book aggregation and scale, quiz attempts, resource files, and the
student's own view of the course). All snippets run from the real Moodle root
(where `config.php` lives, not the symlinked docroot) with
`php /path/to/script.php` over SSH.

## 0. Probe the schema before writing anything

Moodle 4/5 dropped or renamed columns that plugin code, forum posts and old
notes still assume. Print the columns first and build the write around them:

```php
define('CLI_SCRIPT', true);
require('/path/to/config.php');
echo implode(',', array_keys($DB->get_columns('lesson_pages'))), "\n";
echo implode(',', array_keys($DB->get_columns('lesson'))), "\n";
printf("version=%s release=%s\n", $CFG->version, $CFG->release);
```

Observed in 5.x: `lesson_pages` has **no** `pageorder`, `lesson` has no
`pages`/`firstpageid` (order lives entirely in `prevpageid`/`nextpageid`),
`quiz_slots` has no `questionid`, and `context` keys on `instanceid` — not
`instance`. A script written against the old names fails on the first write
with a generic message (see §5).

## 1. Run every probe query in its own try/catch

```php
function q($DB, $label, $sql, $params = []) {
    try {
        foreach ($DB->get_records_sql($sql, $params) as $r) {
            $out = [];
            foreach ((array)$r as $k => $v) { $out[] = "$k=" . (is_string($v) ? mb_substr($v, 0, 52) : $v); }
            echo '  ' . implode(' ', $out) . "\n";
        }
    } catch (Throwable $e) {
        echo "== $label ERROR: " . $e->getMessage()
           . ' | ' . ($e instanceof dml_exception ? $e->debuginfo : '') . "\n";
    }
}
```

One unknown column otherwise aborts the whole dump at the first statement and
the empty output reads like "the tables are empty".

## 2. Section names and summaries

`course_update_section()` / `core_course_update_sections` report success and
do **not** persist `summary` (and often `name`) on `topics` courses. Write
directly and rebuild:

```php
require_once($CFG->dirroot . '/course/lib.php');
$DB->set_field('course_sections', 'summary', $txt, ['course' => $cid, 'section' => $n]);
$DB->set_field('course_sections', 'summaryformat', FORMAT_HTML, ['course' => $cid, 'section' => $n]);
$DB->set_field('course_sections', 'name', $name, ['course' => $cid, 'section' => $n]);
rebuild_course_cache($cid, true);
```

Then `php admin/cli/purge_caches.php`. Keep the intended text in a JSON file
(`{"names": {...}, "summaries": {...}}`) and make the script read it, so the
same file becomes the verification oracle in §4.

## 3. Lesson page order

There is no order column. Walk the linked list from the page whose
`prevpageid = 0` and compare the sequence with what you expect:

```php
$pages = $DB->get_records('lesson_pages', ['lessonid' => $lid]);
$byid = []; foreach ($pages as $p) { $byid[$p->id] = $p; }
$cur = null; foreach ($pages as $p) { if ((int)$p->prevpageid === 0) { $cur = $p; } }
$i = 0; $seen = [];
while ($cur && !isset($seen[$cur->id])) {
    $seen[$cur->id] = 1; printf("[%d] %s\n", ++$i, mb_substr($cur->title, 0, 60));
    $cur = ((int)$cur->nextpageid > 0 && isset($byid[$cur->nextpageid])) ? $byid[$cur->nextpageid] : null;
}
printf("alcanzadas=%d de %d\n", $i, count($pages));
```

`alcanzadas < count($pages)` means an orphan branch; `alcanzadas == count` in
the right order means there is nothing to repair — do not invent a reorder
script. If pages are genuinely misordered, rewrite `prevpageid`/`nextpageid`
(and the head page's `prevpageid = 0`), never a `pageorder` field.

## 4. Verify through a second channel

Exit code 0 is not verification. Compare the live course against the source
JSON through the web service and count matches per section:

```python
# ws.contents(courseid) returns sections[name, summary, modules]
correct = sum(1 for n, s in wanted.items()
              if live[n]['name'] == s['name'] and live[n]['summary'].strip() == s['summary'].strip())
print(f"secciones correctas: {correct}/{len(wanted)}")
```

Same for lessons (`mod_lesson_get_pages`) and quiz slot counts (below). Report
the fraction, not "applied".

## 5. Reading the generic DB error

`!!! Error al leer de la base de datos !!!` / `!!! Error escribiendo a la base
de datos !!!` are the CLI message handler swallowing the cause. Set the real
error out of the exception:

```php
try { $DB->set_field('lesson_pages', 'pageorder', 1, ['id' => 1405]); }
catch (Throwable $e) { echo $e->getMessage(), "\n", $e->debuginfo, "\n"; }
// -> Error escribiendo a la base de datos
//    Unknown column 'pageorder' in 'SET'
```

`dml_exception::$debuginfo` carries the SQL and the driver message; the fix is
almost always a column that does not exist in this version.

## 6. Quiz slot counting and question categories

`quiz_slots.questionid` no longer exists. Count resolved questions through
question references:

```sql
SELECT q.id, q.name,
       (SELECT COUNT(*) FROM {quiz_slots} s WHERE s.quizid = q.id) AS slots,
       (SELECT COUNT(*) FROM {quiz_slots} s
          JOIN {question_references} qr ON qr.itemid = s.id
               AND qr.component = 'mod_quiz' AND qr.questionarea = 'slot'
          JOIN {question_bank_entries} qbe ON qbe.id = qr.questionbankentryid
        WHERE s.quizid = q.id) AS conpreg
FROM {quiz} q
JOIN {course_modules} cm ON cm.instance = q.id
JOIN {modules} m ON m.id = cm.module AND m.name = 'quiz'
WHERE cm.course = :cid AND cm.deletioninprogress = 0
```

A quiz showing `slots=10 conpreg=0` was created with empty slots — the import
resolved no questions.

Categories do **not** live in the course context. Each quiz module owns a
context at `contextlevel = 70` with its own `Por defecto en <quiz name>`
category, and reusable banks sit in whatever context they were imported to.
Locate them by name across all contexts, then write the questions into the
quiz's own category (`question_bank_entries.questioncategoryid`) instead of
re-running an import that silently finds nothing in the course:

```sql
SELECT qc.id, qc.contextid, qc.name, ctx.contextlevel, ctx.instanceid
FROM {question_categories} qc JOIN {context} ctx ON ctx.id = qc.contextid
WHERE qc.name LIKE '%Tema 1%';
```

## 7. Duplicate and pending-deletion modules

Two signals before deleting anything: identical `{files}.contenthash` inside
`mod_resource` (join `{files}` → `{context}` level 70 → `{course_modules}` →
`{course_sections}` to get cm + section), and duplicate `news` forums with 0
discussions. After removing a module, `course_modules.deletioninprogress`
stays non-zero until cron runs:

```bash
php admin/cli/cron.php        # then re-count deletioninprogress for the course
```

Report the count before and after; "deleted" is only true at 0.

## 8. Real module order: read `course_sections.sequence`

Never judge intra-section order with `ORDER BY cm.id` or
`get_records('course_modules', [...], 'id ASC')`. Ids follow creation order, and
a course assembled by imports has resources created *after* the lesson they are
supposed to follow. Walk the sequence instead:

```php
$secs = $DB->get_records('course_sections', ['course' => $cid], 'section ASC');
foreach ($secs as $num => $sec) {
    if (!$num) { continue; }
    foreach (explode(',', (string)$sec->sequence) as $cmid) {
        if (!$cmid) { continue; }
        $cm = $DB->get_record('course_modules', ['id' => (int)$cmid]);
        if (!$cm || $cm->deletioninprogress) { continue; }   // orphan/pending
        $name = $DB->get_field('modules', 'name', ['id' => $cm->module]);
        echo "  S{$num} {$name}:{$cm->instance}\n";
    }
}
```

Symptom of getting it wrong: the same finding repeated once per section
("first module is not a lesson", "quiz is not last") — that is a defect in the
auditor. Fix the query and re-run before reporting anything; a real structural
problem shows up in one section, not in all nine.

Module type is **not** on `course_modules`: there is no `modname` column.
Filter with `JOIN {modules} m ON m.id = cm.module AND m.name = '<type>'`. A
resource/quiz count that comes back 0 is that join failing, not an empty
course.

## 9. Grade book: aggregation, scale, regrade

The aggregation constants are **globals** defined in `lib/grade/constants.php`.
`grade_category::AGGREGATE_MEAN` does not exist — the class exposes no
constants at all and the script dies with `Undefined constant`:

```php
$gc = grade_category::fetch_course_category($cid);
$gc->aggregation = GRADE_AGGREGATE_MEAN;      // 0
$gc->fullname    = $course->fullname;         // root category is often left as "?"
$gc->update();

$ci = grade_item::fetch_course_item($cid);
$ci->grademax = 10;
$ci->grademin = 0;
$ci->update();

grade_regrade_final_grades($cid);             // without this the totals stay stale
```

Changing the aggregation alone does not re-scale the total: the course item
keeps whatever `grademax` it was born with (`90` for nine quizzes of 10) while
the per-quiz items already read 10. Verify by dumping `grade_items` with
`itemtype='course'`, every `itemtype='mod'` row by `sortorder`, and
`grade_categories` at `depth=1`.

## 10. `quiz.attempts = 0` means unlimited

Zero is "unlimited", not "one try". A course designed as one attempt per
theme quiz must say so:

```php
$DB->set_field('quiz', 'attempts', 1, ['id' => $quizid]);
```

Left at 0, a student retakes until scoring 10 and the grade stops meaning
anything. Dump `attempts`, `grademethod`, `sumgrades`, `grade` per quiz in one
pass before calling the assessment ready.

## 11. Resource files: count through file storage, dedupe by hash

`{files}.itemid` for `mod_resource` is the *revision*, not the cm instance.
Count the real files by context area:

```php
$fs  = get_file_storage();
$ctx = context_module::instance($cm->id);
$files = $fs->get_area_files($ctx->id, 'mod_resource', 'content', false, 'filename', false);
if (count($files) !== 1) { echo "  cm{$cm->id} files=" . count($files) . " MAL\n"; }
```

A resource with 0 files is a broken module; two with the same `contenthash` are
the same document under two names (renamed duplicates stay byte-identical, so
name comparison finds nothing).

## 12. Prove the course as a student

`get_fast_modinfo($cid, $userid)` answers "what does this learner actually
see" in one call — course `visible`, every `cm->uservisible`, order by
`sectionnum`:

```php
$info = get_fast_modinfo($cid, $studentid);
foreach ($info->get_cms() as $cm) {
    if (!$cm->uservisible) { $hidden[] = $cm->modname . ':' . $cm->name; continue; }
    $visible[$cm->sectionnum][] = $cm->modname . ':' . $cm->name;
}
```

Expect the hidden list to hold only intended items (the question-bank `qbank`
module, not a lesson). `moodle/course:view` is false for the student archetype
in Moodle 4/5 because access comes from enrolment — check `uservisible` plus
`mod/quiz:attempt`, `mod/lesson:view`, `mod/resource:view` instead, and do not
report that capability as broken access.

An empty question category sitting at the **top level** of the course context
(typically an import leftover) cannot be removed by a `parent != 0` guard and
is invisible to students — leave it rather than loosening the guard.

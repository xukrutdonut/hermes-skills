# Instrumento de investigación dentro de Moodle (mod_questionnaire)

Patrón para convertir una instalación Moodle existente en un sistema de recogida de
datos de estudio: curso propio, cuestionarios en fases, campos de perfil como
metadatos, entrada de participantes por código, y exportación reproducible.

Regla de reparto de scripts, no negociable:

- `install_<x>.php` — el ÚNICO que escribe. Idempotente.
- `extract_<x>.php` y `*_export.php` — `define('CLI_SCRIPT', true)` y cero
  `insert_record`/`update_record`. Un exportador que escribe invalida el estudio.
- Backup SQL de las tablas que se tocan ANTES de la primera escritura
  (`mysqldump ... > ~/backups/pre_<tag>_<fecha>.sql`) y su tamaño en el README.

## Esquema útil de `questionnaire`

Campos que gobiernan el comportamiento (probar con `$DB->get_columns()` antes de
asumir): `name`, `sid` (enlaza con `questionnaire_survey` y las preguntas viven en
`questionnaire_question` con `surveyid = sid`), `qtype`, `resp_eligible`,
`resp_view`, `anonymous`, `resume`, `navigate`.

Las constantes de periodicidad (`QUESTIONNAIREUNLIMITED`, `QUESTIONNAIREONCE`,
`QUESTIONNAIREDAILY`) **no están** en `mod/questionnaire/lib.php` — ahí solo hay
`QUESTIONNAIRE_RESETFORM_RESET` (26) y `QUESTIONNAIRE_RESETFORM_DROP` (29). No
pierdas tiempo con grep en `lib.php`: resuelve el comportamiento leyendo los
campos del registro (`resp_eligible`) o los ficheros de clase del módulo.

## Instalador idempotente

Estructura mínima, en este orden, cada paso con su guarda por nombre:

```php
define('CLI_SCRIPT', true);
require('/ruta/a/config.php');
require_once($CFG->dirroot . '/course/lib.php');
require_once($CFG->dirroot . '/course/modlib.php');

// 1. categoría
get_course_categories() / $DB->get_record('course_categories', ['name' => $catname]) ?: create
// 2. curso ($DB->get_record('course', ['shortname' => 'INVRA']) ?: create_course(...))
// 3. secciones: course_create_sections_if_missing($course, [0..4])
// 4. módulos: buscar cm por (course, module, name) antes de add_moduleinfo()
// 5. campos de perfil: profile_field_* vía 'user_info_field' + 'user_info_category'
```

`add_moduleinfo()` con `course/modlib.php` es la vía para crear página y
cuestionario sin pasar por el formulario web; el `moduleid` se resuelve con
`$DB->get_field('modules', 'id', ['name' => 'questionnaire'])`.

## Auto-matriculación por código (participantes sin matrícula masiva)

Reutiliza la instancia `enrol` existente (`courseid` + `enrol = 'self'`) en vez de
crear otra — dos instancias self duplican la pantalla de matrícula y rompen la
idempotencia.

```php
$inst->status   = 0;                 // ENROL_INSTANCE_ENABLED = 0  (0 = HABILITADA)
$inst->roleid   = 5;                 // student
$inst->customchar1 = 'CODIGO-DEL-ESTUDIO';
$inst->customchar2 = 'Texto instructivo para quien entra.';
$inst->customint4  = 1;              // mostrar el campo de código
$inst->enrolstartdate = $inst->enrolenddate = $inst->enrolperiod = 0;
$DB->update_record('enrol', $inst);
```

Trampas que cuestan una hora cada una:

- `status = 1` significa DESHABILITADA. Si el diagnóstico dice «Matriculación
desactivada o inactiva» con `status = 0`, el problema está en las fechas, en el
contexto de usuario o en `enrol_plugins_enabled`, no en `status`.
- `can_self_enrol()` / `is_self_enrol_available()` dependen del usuario en sesión:
en CLI hay que montarla, o siempre responde NO.

```php
$USER = get_complete_user_data('id', $userid);
\core\session\manager::set_user($USER);
$plugin = enrol_get_plugin('self');
$inst   = $DB->get_record('enrol', ['courseid' => $cid, 'enrol' => 'self'], '*', MUST_EXIST);
var_dump($plugin->is_self_enrol_available($inst));
```

Comprobaciones de soporte con una sola consulta: `enrol_plugins_enabled` contiene
`self`, `enrol_self`/`self_enabled = 1`, `course.visible = 1`.

## Verificar el instrumento antes de difundir el código

1. **Formularios reales, no HTML supuesto.** Renderiza `mod/<mod>/complete.php`
   con `$_GET`/`$_SERVER` falsos y cuenta campos: `substr_count($html, 'type="radio"')`,
   `'<textarea'`, `'type="checkbox"'`. Un cuestionario de 20 preguntas con 0 radios
   no está instalado, está roto.
2. **Exportación end-to-end con una respuesta sintética.** Inserta una respuesta de
   prueba, ejecuta el exportador, revisa los CSV (una fila por respuesta, valores
   correctos, seudónimo estable) y **bórrala** dejando el instrumento en 0 respuestas.
   Reporta el estado final: un export que funciona sobre datos inventados que se
   quedaron dentro contamina la línea base.
3. **Seudonimización con el mismo salt que los datos históricos.** El hash solo es
   comparable entre cursos si reutiliza el salt ya usado; un salt nuevo produce
   identificadores válidos pero inútiles para emparejar series.

## No renderices `course/view.php` desde CLI

`require('course/view.php')` en CLI termina en la comprobación de redirección de
Moodle («redirection not admitted» en CLI): obtienes una página vacía o un error y
ninguna prueba de que el curso se ve bien. Verifica por piezas: `mod/<mod>/complete.php`
para el formulario, `$DB` para la estructura, y el navegador real (con sesión) para
la vista del estudiante.

## Probar que dos hostnames sirven la MISMA instancia

Antes de difundir una URL, prueba identidad, no solo que responde 200: compara la
huella de revisión de assets del tema (`theme/styles.php/<theme>/<rev1>_<rev2>/…`)
en ambos hosts. Misma revisión ⇒ mismo código y misma BD; revisión distinta ⇒ hay
dos instalaciones y el contenido creado en una no existe en la otra. Complementa con
el número de `config.php` reales del dominio y el `wwwroot` condicional del mismo
(donde `config.php` decide la URL según `HTTP_HOST`, la URL "canónica" del README
puede ser la que da 502: documenta la que sirve).

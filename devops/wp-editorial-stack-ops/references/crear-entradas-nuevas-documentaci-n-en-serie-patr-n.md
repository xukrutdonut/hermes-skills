# Crear entradas nuevas / documentación en serie (patrón)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Para publicar posts nuevos en neuropediatoolkit.org (no editar los existentes), el flujo que
encaja con un tema de fondo del usuario es:

1. **Crear la categoría** una vez y reusarla para toda la serie:
   `~/wpcli-hosting.sh term create category "Nombre" --description="..."` → imprime
   `Success: Created category N`. Guarda el `term_id` para asignarlo a cada post.
2. **Reunir datos REALES antes de delegar el redactado.** La memoria persistente miente a
   menudo (p. ej. recordaba la V100/ninfer "caída desde..." cuando `curl /v1/models` la
   devolvía *loaded*). Para un inventario/documentación, sondea en vivo: `nvidia-smi -L`,
   `lspci | grep -iE 'vga|3d|display'`, `docker ps --format '{{.Names}} {{.Image}}'`,
   `curl -m 6 http://<host>:<port>/v1/models`, `docker node ls`, `docker stack ls`,
   `grep -m1 'model name' /proc/cpuinfo`, `free -h`. Nunca copies el hardware de memoria.
3. **Delega el redactado a subagentes** (`delegate_task`), UNO por entrada, cada uno con el
   contexto ya verificado dentro del `goal` (estructura HTML exacta a producir, el hardware
   real tal cual salió de los comandos, y la ruta de archivo donde debe escribir el draft).
   Los subagentes no saben nada de esta conversación: pasa TODO lo que necesiten, o
   alucinarán datos no verificados. Backend preferido del usuario para esto = subagentes.
4. **Publica y verifica**: recoge los drafts (los subagentes devuelven ruta de archivo +
   título), y con `~/wpcli-hosting.sh post create --post_title=... --post_status=publish
   --post_category=<term_id> --post_content="$(cat draft)"`, luego `post list
   --category=<term_id> --fields=ID,post_title` para confirmar que todas cayeron en la
   categoría.
- El wrapper `~/wpcli-hosting.sh` toma los args tal cual los pasaría `wp` (los re-escapa con
  `printf %q`), así que un árbol de posts se monta entero operando desde .105 sin tocar PHP.
- **Verifica el fichero que te devuelve el subagente antes de usarlo.** Un `status=completed`
  + ruta no es un hecho: un subagente llegó a "completed" con resumen «escribo el HTML y
  verifico» y el fichero NO existía. Comprueba con `ls`/`read_file`; si falta, reescríbelo tú
  o redispáchanlo con la instrucción de escritura explícita.
- **Audita el draft del subagente contra los datos verificados antes de publicar — no lo subas
  crudo aunque le pasases el contexto en el `goal`.** Incluso con el hardware real inyectado,
  los subagentes inventaron especificaciones concretas (marca de un UPS, "HBM2y", "24 Xe
  cores", "Hailo-8L", tok/s no medidos, y una config OVMS con `path`/`file_system_path`
  cuando la real usa `base_path`). Publicar eso introduce datos falsos en un sitio clínico.
  Señal a buscar: todo NÚMERO o CAMPO de config que no salió literal de `nvidia-smi`,
  `lspci`, `/v1/models`, `config.json` o `docker stack ls`. Reescribe las entradas afectadas
  con lo medido; aunque el usuario prefiera delegar, valora la **exactitud** por encima de la
  delegación.
- Flujo de publicación completo: `scp` del draft a Hostinger (`sshpass -p ... scp -P 65002
  draft.html u691704582@89.117.169.108:/tmp/`), luego `wp post create --post_status=publish
  --post_content="$(</tmp/draft.html)" --post_category=<term_id>` (el `$(<...)` pasa el HTML
  entero sin truncado), y VERIFICA con `post get <ID> --field=post_status` + `--field=post_content`
  contando caracteres: la longitud debe **igualar** la del archivo fuente y el term
  `category` id debe ser el correcto. Borra los `/tmp/wp-*.html` del hosting al terminar.


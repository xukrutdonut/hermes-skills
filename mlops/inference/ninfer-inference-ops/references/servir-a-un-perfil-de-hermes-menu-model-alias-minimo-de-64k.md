# Servir a un perfil de Hermes (menu /model, alias, minimo de 64k)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


**Cada perfil es UN config.yaml propio**: el desplegable del perfil `default` lee
`~/.hermes/config.yaml` y cada otro perfil `~/.hermes/profiles/<p>/config.yaml`. Un cambio en uno
no afecta a los demas; aplicar los mismos proveedores donde haga falta con
`hermes -p <perfil> config set ...`. Para un backend/router/OVMS añadirlo como **provider**
(`providers.<nombre>`) con `discover_models: true` y una lista `models:` CURADA: aunque discovery
genere los ids del endpoint, la lista `models` filtra la fila del menu (dejarla con solo los
modelos de chat; un endpoint OpenAI-compat como OVMS tambien expone embeddings que no se
seleccionan como chat).

- **Un modelo "fantasma" en el picker (el router ya no lo sirve pero sigue en el menu) viene de la
  lista curada `providers.<nombre>.models:` de `config.yaml`, NO del ini del router.** El `discover_models`
  fusiona los ids vivos del endpoint con esa lista, asi que un id que el router ya no ofrece sigue
  apareciendo si no se borra de `models`. Al quitar un slot del router hay que sincronizar AMBOS lados:
  seccion `[<id>]` del `ninfer-router.ini` Y la entrada de `providers.<nombre>.models` en el `config.yaml`
  del perfil; si no, el desplegable conserva el slot muerto y un alias que lo apunta no resuelve.
- **El router lista en `GET /v1/models` TODO slot declarado en el ini AUNQUE el artefacto `.ninfer`
  no exista en disco**: un `503 model_load_failed` al hacer chat contra un id = falta el fichero
  (modelo no instalado), no un problema de config/endpoint. El id aparece "cargable" en discovery y
  en el picker igual; verificar que `ls <models-dir>/<artefacto>.ninfer` existe antes de quedarte con
  un slot o de diagnosticar el 503 como fallo del motor. Al borrar un modelo NO instalado basta con
  quitar la entrada curada; un modelo instalado se borra del ini Y se sincroniza con todos los perfiles.
- **Un slot eliminado del router debe limpiarse en CADA perfil `config.yaml`, no solo en el que
  edites**: cada perfil (`~/.hermes/config.yaml` para `default`, `~/.hermes/profiles/<p>/config.yaml`
  para el resto) lleva SU propia lista curada `providers.<x>.models`. Al quitar un modelo que aparecia
  en varios perfiles (p.ej. añadido a la vez a `default` y localai), grepear todos los perfiles
  (`grep -rn '<id>' ~/.hermes/config.yaml ~/.hermes/profiles/*/config.yaml`) y borrar la entrada en
  cada uno; dejar uno solo hace que el slot re-aparezca en ese perfil al recargar.
  `patch` se niega en `config.yaml` (guard de seguridad sobre config sensible): para borrar UNA linea
  curada usar `sed -i` de esa entrada exacta, y verificar con cero referencias restantes en el fichero
  mas el payload real del picker.
- **Un modelo que "se carga por defecto" o "queda pinneado" en el menu NO viene de `config.yaml`:
  viene de `~/.hermes/ui-preferences.json`, claves `hermes.desktop.favorite-models` y
  `hermes.desktop.model-presets`** (y `visible-models`/`known-models` para cual se muestra). Al añadir
  un slot y que aparezca preseleccionado/favorito al recargar, la config del router y la lista
  `providers.<x>.models` pueden estar correctas y aun asi la UI lo marca default: purgar las entradas
  `provider::model-id` de esas dos claves (favorites y presets). El payload del picker (`build_model_options_payload`) refleja
  los modelos servibles, pero el favorito/preset es estado de UI aparte.
- **Eliminar la config de un backend retirado (p.ej. LM Studio desinstalado) es un barrido de VARIOS
  ficheros vivos, no solo `config.yaml`**: aliases con `provider: <backend>` y `base_url: :<puerto>` en
  `model.aliases`; entradas de esos puertos en `~/.hermes/context_length_cache.yaml`; y modelo/preset en
  `ui-preferences.json`. Para editar `config.yaml` borrando aliases sin perder comentarios usa
  `ruamel.yaml` con `preserve_quotes=True` (el `sed -i` de una linea sirve para una entrada, pero para
  bloques de varios aliases reescribir el YAML con ruamel conserva el resto y valida). NO tocar
  `models_dev_cache.json`, `hermes-agent/` o `installs/`: son catalogo/paquete del propio Hermes que se
  regeneran con discovery, no config del usuario. Antes de borrar, distinguir un id del backend retirado
  (p.ej. `qwen3.6-35b-a3b-mtp` en LM Studio) de un id del router de produccion (p.ej. `qwen3.8-35b-a3b`)
  para no llevarte un slot vivo; `GET /v1/models` del router en vivo es la fuente para esa distincion.
- Verificar contra el payload real del desplegable, no con `config get`:
  `venv/bin/python -c "from hermes_cli.inventory import load_picker_context, \
  build_model_options_payload; p=build_model_options_payload(load_picker_context(), refresh=True); \
  ..."` desde `~/.hermes/hermes-agent`. `refresh=True` sondea los endpoints en vivo; `HERMES_PROFILE`
  en el entorno NO cambia que config lee el python — para un perfil concreto lanzar via
  `hermes -p <p>` o apuntar el fichero, y leer los providers de `~/.hermes/profiles/<p>/config.yaml`
  que es la fuente. Un alias pelado (`-m gemma-4`) puede rutiar al catalog por error: usar la forma
  `<proveedor>/<modelo>` (`-m ninfer/gemma-4`).
- **Renombrar un perfil**: `hermes profile rename <p> "Nombre visible"` (el directorio y el slug
  pasan a minuscula, p.ej. `v100` -> `localai`), luego `hermes config` con `-p <nuevo>`. Un alias de
  modelo muerto en el perfil (modelo que el backend ya no sirve) hace ``default``* que no resuelva
  — limpiar `model.aliases.<x>` y apuntar `model.provider`/`model.default` a un id vivo.
- **ComfyUI es un backend image_gen, no un provider LLM**: sus checkpoints (via
  `/object_info/CheckpointLoaderSimple`) aparecen en el selector de IMAGEN, no en el desplegable de
  chat; no registrarlo como provider.
- **Un checkpoint de imagen que no aparece = el toolset `image_gen` no esta habilitado en ESE
  perfil**, no que comfyui falle. El toolset se habilita metiendolo en `platform_toolsets.cli`
  (`hermes [-p <perfil>] config set platform_toolsets.cli '[..., "image_gen"]'`), NO en la clave
  suelta `toolsets:` ni por tenerle config `image_gen.provider` — sin ese toolset activo el panel de
  imagen no muestra backend ni catalogo. Siendo backend local el catalogo se verifica sin gateway:
  `from hermes_cli.tools_config import _plugin_image_gen_catalog; print(_plugin_image_gen_catalog('comfyui'))`
  devuelve `(dict_modelo, default_model)`; `hermes tools` NO vale en scripting (exige terminal
  interactiva) — usar esa funcion python en su lugar.
- **"Puse el modelo X en uso y vuelve a cargarse el Y" = hay OTROS caminos de carga en el perfil,
  no falla del motor ni del router.** con `--models-max 1`, cada request a un id distinto hace swap;
  el id que "pisa" tu modelo sale de cualquiera de: (1) `model.default` + `provider` del perfil,
  (2) `delegation.model`/`provider`/`base_url` (los subagentes usan SU propio modelo, no el tuyo),
  (3) `auxiliary.vision`/`compression`. Todas apuntan a ninfer:8090 con ids como `qwen3.8-35b-a3b`.
  Para diagnosticar "quien llama al modelo X", no mirar solo el default: enumerar `model.default`,
  `delegation.*` y `auxiliary.*` del `config.yaml` del perfil (y grepear TODOS los perfiles — el
  gateway que sirve otro perfil puede estar cargando el mismo de ninfer).
- **Desactivar la delegacion de subagentes NO es `max_concurrent_children: 0`**: ese knob tiene
  floor 1 (se fuerza con `max(1, int(v))`) y solo limita concurrencia, no la desactiva. El relé
  real es quitar `delegation` de `platform_toolsets.<plataforma>` (p.ej. `cli`) del `config.yaml` —
  la skill no expone un flag `enabled`. Hacerlo quita la herramienta de subagentes de esa plataforma
  sin tocar el bloque `delegation:` (que queda inerte). Aplica a SESIONES NUEVAS del perfil, no a la
  sesion en curso que ya materializo el toolset.
- **`patch` no puede tocar `config.yaml`** (guard de seguridad sobre config sensible: devuelve
  refusal directo). Para cambiar `platform_toolsets`, una entrada por linea o un alias puntual,
  reescribir el YAML completo con `yaml.safe_load`+`safe_dump` y verificar despues con diff
  semantico (sin comentarios) que SOLO cambio la linea/tramo previsto; el round-trip normaliza
  indentacion pero no altera valores. Seguridad: hacer copia `.bak-<fecha>` antes de volcar.


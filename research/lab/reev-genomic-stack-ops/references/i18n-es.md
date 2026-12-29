---
version: 1
name: reev-i18n-es
description: Cómo montar i18n español-por-defecto en el frontend del fork REEV (vue-i18n + delegación masiva).
---
# REEV frontend i18n — español por defecto (vue-i18n)

Convertir el fork a interfaz en español por defecto (con `en` como fallback y conmutador).
Referencia para continuar el trabajo iniciado 2026-11-16 (scaffold verificado; flujo principal + 4 estáticas ya convertidos inline; quedan ~24 vues de tarjetas y detail views).

## Por qué vue-i18n v9
- Vue es 3.3.13. `vue-i18n@^9.14.5` es la versión correcta (v11 exige Vue 3.5+).
- No había NINGUNA infraestructura i18n: todo en inglés hardcodeado en ~43 vues de `frontend/src` + el submodulo `ext/reev-frontend-lib`. Medido: ~1680 segmentos de texto traducibles en app+lib.
- Escala de elección del usuario: traducir TODA la UI de la app (`frontend/src`, excluido `ext/`) en esta iteración; el submodulo queda en inglés (es otro repo + gitlink).

## Arquitectura
- `frontend/src/i18n/index.ts`: `createI18n({ legacy:false, globalInjection:true, locale: getInitialLocale(), fallbackLocale:'en' })`. `DEFAULT_LOCALE='es'`, `SUPPORTED_LOCALES=['es','en']`, persistencia en `localStorage['reev.locale']`. Exporta `setLocale(locale)` y `currentLocale()`.
- `frontend/src/i18n/locales/en.ts` + `es.ts`: tipados `Record<string, unknown>` (LOOSELY TYPED) — si se tipa el mensaje con schema estricto, `vue-tsc` rompe cada vez que se añade una clave. `en` es la fuente de verdad del set de claves; `es` lo traduce.
- Cableado: `app.use(vuetify).use(router).use(pinia).use(i18n)` en `src/plugins/index.ts`.
- Título de pestaña: `src/router/index.ts` hace `document.title = route.meta.title ?? i18n.global.t('app.title')`. Al cambiar idioma, `LanguageSwitch.vue` re-ejecuta esa resolución con `nextTick`.
- Conmutador: `src/components/LanguageSwitch/LanguageSwitch.vue` (menú Vuetify con `mdi-translate`), añadido en `PageHeader`.
- Instalar: `npm install vue-i18n@^9 --no-audit --no-fund` con Node 20 (`PATH=$HOME/.nvm/versions/node/v20.20.2/bin:$PATH`).

## Uso en componentes
- Templates: `$t('clave')` (globalInjection activo). Atributos: `:label=`, `:title=`, `:hint="$t('clave')"`.
- `<script setup>`: `import { useI18n } from 'vue-i18n'; const { t } = useI18n()`.
- Claves: `<kebab-componente>.<sección>.<id-corto>`, p. ej. `searchBar.placeholder`, `seqvarDetails.title`, `loginView.signIn`. Grupo = kebab name del fichero; único por fichero.
- PITFALL vue-i18n NO resuelve una clave plana con puntos si el locale la guarda como hijo plano: los locales tienen que ser un árbol ANIDADO que coincida con el path de la clave. Tipa suelto (`Record<string, unknown>`) para que añadir claves no rompa vue-tsc.

## NO traducir (rompería lógica o es dato)
Iconos `mdi-...`, clases CSS, URLs/emails, nombre de marca `neuropediaLAB-REEV`, genes/accesiones/HGVS, nombres de criterio ACMG (PVS1/PM2/PP3...), enums usados como dato (`'pathogenic'`, `'likely benign'`), interpelaciones dinámicas, `__APP_VERSION__`. Cuando una cadena es a la vez dato y leyenda, traduce solo la aparición mostrada.

## Delegación masiva (OPCIONAL — exige backend UP): 2 subagentes, fusión central
- PITFALL: antes de lanzar los subagentes, verifica que el backend de inferencia que los atiende (aquí ninfer :8090) responde (`curl :8090/v1/models`). Si está caído, TODA la tanda cae a la vez con `Connection error` y no arranca nada — pasa a conversión inline. En 2026-11-16 fallaron así los 2 subagentes y se hizo a mano.
- El orquestador NO toca `en.ts`/`es.ts`; los subagentes convierten solo sus `.vue` y devuelven el JSON `{ clave: { en, es } }` a `/tmp/reev_i18n_group{N}.json`. Las claves se fusionan en `en.ts`/`es.ts` al final (evita conflictos de merge entre subagentes sobre los mismos locales).
- Escribir primero un fichero de convenciones (como `/tmp/reev_i18n_conventions.md`) y pasárselo a ambos; repartir los archivos en grupos disjuntos por `delegate_task` (máx. 2 concurrentes).
- Cada subagente: edita SOLO sus `.vue`, nunca `ext/`, nunca los locales. Contrato de salida: `{en,es}` + `DONE keys=<n>`.
- Prohibiciones de convención: no traducir datos (ver arriba); SI hay duda dato-vs-leyenda, NO convertir y anotarlo.
- Recordar escapar `$t('...')` en los parámetros de `delegate_task` para no romper el parseo JSON de la llamada.

## Tests (chrome ya traducido)
- PITFALL raíz: hay DOS instancias de `@vue/test-utils`+`vue` — la de `node_modules` y la vendida en el submodulo (`src/ext/reev-frontend-lib/node_modules`, SEPARADA). `config.global` del setup de la app (tanto `config.global.plugins` como `config.global.mocks`/`$t`) NO se propaga a los mounts que hace `setupMountedComponents` del lib: ese util pasa `global.plugins` fijos (router+vuetify+pinia) y usa su propia copia de test-utils. Registrar un mock global de `$t` en `vitest.setup.ts` arregla los mounts con el `mount()` de la app (p. ej. `TermsView.spec.ts`) pero NO los que montan por `setupMountedComponents` (LoginView/PageHeader/VerifyEmail siguen con `_ctx.$t is not a function`).
  - Consecuencia: un spec de un componente convertido que use `setupMountedComponents` NO se puede salvar con un mock global — hay que reescribirlo para montar con el `mount()` de la app (`global.plugins: [vuetify, i18n]`) y asertar el texto del locale por defecto (es). Verificación rápida de afectación: `grep -l setupMountedComponents <specs de componentes convertidos>`.
  - `TermsView.spec.ts` (modelo): monta con `mount()` + `global.plugins: [vuetify]` (i18n viene ahora del mock global) y aserta `neuropediaLAB-REEV es un software solo para uso en investigación`.
- Si un spec asserta texto en inglés de una vista ya traducida, actualiza el assert al string en es (el default testeado es es); no dejes el assert en inglés esperando que el componente lo siga produciendo.

## Conversión masiva en bloque (scripts de reemplazo exacto)
- Para tarjetas/formularios con decenas de literales (p. ej. `ClinvarsubCard`, `CaseInformationCard`) el reemplazo scripteado (leer → lista de `(old,new)` exactos con verificación de que cada `old` existe → `str.replace`) convierte el fichero entero en una llamada, mucho más rápido y seguro que decenas de parches.
- PITFALL: `str.replace(old, new, 1)` en el bucle solo reemplaza la PRIMERA ocurrencia — un literal que aparezca 2 veces (p. ej. el mismo mensaje de error en `tryCatch` + `watch`) deja la segunda en inglés a plena vista y el `node --check`/build no lo ve. Usa `str.replace(old, new)` sin contador, o al terminar verifica que no queda inglés: `grep -rnE '>Fix Errors </v-btn>|>Evidence<|Clinical Significance<' <dir>` revisando los literales que sabes haberte saltado.
- Ojo con atributos multi-línea (`:label="...condic ? A : B"`): acierta el `old` con los saltos de línea EXACTOS o nunca matchea; cuando un literal no casé, imprímelo y ajusta la inden‌tación en el `old`, no el `new`.

## Cierre del ciclo
1. Fusionar (o añadir) todas las claves de `/tmp/reev_i18n_group{A,B}.json` a `en.ts` y `es.ts`.
2. Tipo + build: `cd frontend && npm run type-check` (OJO: este fork NO tiene `tsconfig.app.json`; pasárselo a vue-tsc da TS5058) y `vite build` con `NODE_OPTIONS='--max-old-space-size=8192'` (el heap por defecto OOMea).
3. Verificación por partes: el `vite build` debe quedar verde a mitad de batch (la base i18n + vistas ya convertidas compilan aunque la long-tail esté sin terminar) — no llegues al final para descubrir un error estructural. En `<script setup>` importa siempre `useI18n` cuando uses `t()` (no asumas que `$t` del template está disponible en script).
4. Test de regresión del chrome ya traducido: vitest de `TermsView.spec.ts` (ver sección Tests).
5. Build imagen + tag `neuropedia<N+1>` + retag `neuropedialab/reev:...` + `sed` del compose (3 líneas) + `docker compose up -d reev-backend reev-celery-worker reev-celery-beat`. Push imagen a `192.168.0.101:5555/reev:...` (daemon ya lo permite por `insecure-registries`).
6. Verificar runtime con browser_exec: `--v-theme-primary` y (crítico para i18n) texto de una vista en español con el locale por defecto.

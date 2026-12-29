# Test de vigencia de contraseñas guardadas (cribado de obsoletas)

Objetivo: dado un requerimiento tipo "testear contraseñas obsoletas, empezar por las repetidas y
luego ir cribando para dejar solo las actualmente funcionantes", clasificar cada ítem login como
**OK** (la contraseña aún entra), **FAIL** (contraseña inválida), **CHALLENGE** (captcha/2FA/WAF),
**NOFORM** (login inexistente/dominio muerto/sin formulario) o **UNCLEAR**, y después borrar solo
lo demostradamente obsoleto.

## 1. Preparar el snapshot y agrupar

- `bw sync --session "$S"` y `bw list items --session "$S" > <scratch>/bw_items.json` (chmod 600);
  filtrar `type==1` y excluir ítems con password vacía.
- Agrupar por `login.password`; usar `sha256(pw)[:8]` como identificador en pantalla (NUNCA
  imprimir la contraseña). Empezar por los grupos con más ítems (reutilización = mayor impacto y
  casi siempre son las contraseñas antiguas).
- Orden útil de cribado: grupo mayoritario → grupos de 10-20 → etc. Anotar en cada ítem el
  `group` (hash) al que pertenece.
- Borrar los temporales con secretos al terminar.

## 2. Pre-filtro de hosts (barato)

- DNS + GET http/https con timeout corto y UA de navegador (hilo concurrente). Clasificar vivos
  vs. no vivos.
- **Un fallo de DNS/timeout/403 NO prueba que el dominio esté muerto** (Cloudflare, geo, DNS
  transitorio). No borrar por esto: solo ayuda a priorizar. Reintentar los dudosos.

## 3. Probar logins con navegador aislado

- Usar `browser_exec` en su sesión por defecto (perfil limpio, sin cookies del usuario — así un
  login OK demuestra que la contraseña funciona, no que hay sesión).
- Lotes de **8-10 sitios por llamada** (~15-30 s cada uno), resultados a un JSON en scratch
  (chmod 600) que se relee y fusiona en cada lote: sobrevive a timeouts.
- Flujo por sitio:
  1. `goto_url(uri_del_ítem)`; si no hay campo password visible, pulsar enlace/botón con texto
     "Iniciar sesión / Log in / Sign in / Entrar / Acceder" (también `href` con login/signin), o
     probar rutas `/login`, `/signin`, `/sign-in`, `/user/login`, `/users/login`, `/account/login`.
  2. Aceptar banners de cookies antes de buscar campos (botones "Aceptar todo / Accept all").
  3. Soportar login en dos pasos: si no hay password pero sí email → rellenar email, pulsar
     Continuar/Next, esperar y rellenar password.
- Relleno robusto (React/Vue ignoran `el.value = x`): usar el setter nativo
  `Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,x)` y despachar
  `input` + `change` con `bubbles:true`.
- **Visibilidad de campos: NO usar `offsetParent !== null`** (devuelve null en elementos
  `position:fixed`, y los modales de login lo son → falsos NOFORM). Usar
  `getBoundingClientRect().width > 1 && height > 1` + `getComputedStyle` visibility/display, y
  excluir `hidden/checkbox/radio/submit`.
- **Submit: incluir `input[type=submit]`**, no solo `<button>` (sitios Rails tipo ifttt tienen
  `<input type=submit name=commit>`; pulsar un botón secundario deja el veredicto en UNCLEAR falso).
  Buscar dentro del `form` del campo password y, si no, botón global con texto login/sign in/
  iniciar/entrar/continuar/submit.
- El helper `js()` de `browser_exec` acepta UNA sola expresión: inyectar usuario/password con
  `json.dumps()` dentro de un f-string, no pasarlos como argumentos adicionales.

## 4. Veredicto (esperar ~6 s tras el submit)

- **OK**: la URL deja la ruta de login (dashboard/home/explore) o el body muestra
  "Salir/Log out/Sign out/Cerrar sesión/Bienvenido/Dashboard" con el nombre del usuario.
  Un SPA puede acabar en una ruta no-login rara (paywall de IFTTT, /home de MPL): también es OK.
- **FAIL**: texto de error explícito ("Invalid email or password", "contraseña incorrecta",
  "credenciales incorrectas", "login failed"...).
- **CHALLENGE**: captcha, "verificación de seguridad", "verify you are human", Cloudflare,
  código 2FA/authenticator → no verificable; dejar marcado para que el usuario lo haga en su Chrome.
- **NOFORM**: ruta de login 404, dominio muerto, TLS fallido, formulario no encontrado → puede ser
  login retirado/migrado; reintentar otra ruta antes de darlo por obsoleto.
- **UNCLEAR**: no decidir a ciegas; corregir el harness o dejar para revisión manual.

## 5. Reglas de seguridad y borrado

- **No probar automáticamente sitios sensibles** (banca/pagos: PayPal, Iberdrola, Gas Natural...;
  administraciones/SSO: san.gva.es, edu.gva.es, universidades; router 192.168.x.x): un intento
  fallido puede bloquear la cuenta o generar alertas. Marcarlos como manuales para el usuario.
- Proponer borrado solo de ítems con **FAIL demostrado** o login/dominio claramente desaparecido;
  los CHALLENGE/UNCLEAR/NOFORM-dudoso se dejan intactos.
- Confirmar el criterio con el usuario antes de borrar; guardar lista de borrados (backup) y usar
  `bw delete item <id> --session "$S"`.
- Los OK con contraseña reutilizada son un **riesgo**: avisar y que el usuario las cambie en cada web
  (el agente no puede rotarlas).
- Nunca escribir contraseñas en el chat ni en los JSON de resultados: guardar solo hashes truncados
  y URLs/usuarios/veredictos.
- **Diálogo JS bloqueante**: si tras pulsar el submit `Runtime.evaluate` (`js()`) se queda en
  timeout, puede haber un `confirm()`/`alert()` o una navegación en curso que bloquea CDP.
  Probar `cdp("Page.handleJavaScriptDialog", accept=True)` y volver a leer `js("location.href")`;
  no dar el intento por fallido sin hacerlo.

## 6. Rotar una contraseña (tras un OK) y guardarla en la bóveda

- Generar la nueva con `secrets` (22 chars con mayúscula, minúscula, dígito y símbolo), guardarla
  en un JSON scratch (chmod 600) y leerla desde ahí; nunca en el chat.
- Buscar la página de cambio de contraseña del sitio (tarjeta/enlace "Contraseña / Seguridad de
  la cuenta / Change password"). En Continuum AEPED: `https://continuum.aeped.es/users/settings`
  → tarjeta Contraseña → `/users/change_password` (campos `#passwordold`, `#password1`,
  `#password2`, botón "Guardar cambios"; confirmación "¡Tu nueva contraseña ha sido comprobada!").
- Rellenar con el setter nativo + eventos `input`/`change`; tras guardar, **verificar de verdad**:
  logout → login con la nueva. El login solo cuenta si la URL deja `/login` y aparece el usuario.
  Rellenar por `#id`/`name` específico del formulario: en Continuum el primer `input[type=text]`
  de la página es el buscador del header (`name=q`), no el email (ids `#UserEmail`, `#UserPassword`).
- Actualizar Vaultwarden: `bw get item <id> --session "$S"` → JSON → cambiar `login.password` →
  `bw edit item <id> "$(base64 -w0 de ese JSON)" --session "$S"` → `bw sync` → comprobar con
  `bw get item` que coincide. (El CLI 2026.11.1 exige base64.)
- Borrar el fichero temporal con la contraseña tras verificar.
- **Sitios sin autoservicio**: `epilepsydiagnosis.org` no tiene cambio de contraseña estando
  logueado; solo `/recovery.html` (email + reCAPTCHA v2). No intentar resolver reCAPTCHA desde el
  navegador automatizado: pasar el email y el flujo al usuario en su Chrome (usar una contraseña
  nueva generada en fichero 600 que él copia desde ahí) y luego actualizar la bóveda.

## 7. Cerrar cuentas (delete account)

- IFTTT: `https://ifttt.ai/settings` → "Delete my account" → `/settings/confirm_deletion`: rellenar
  `input[name=password]`, marcar `input[name=delete_locker]` (borra también el locker/contenido) y
  pulsar `input[name=commit]`; confirmación en `/settings/goodbye` ("Your account has been deleted").
- Prezi: `https://prezi.com/settings/delete-account/` → botón "Borrar cuenta"; NO borra al instante:
  envía un correo de confirmación a la cuenta (enlace válido 3 h). Hay que abrirlo y pulsarlo; después
  comprobar que la cuenta ya no existe. (La URL existe aunque no se vea en el menú de settings.)
- Borrar el ítem de la bóveda cuando la cuenta esté confirmada cerrada (o el usuario lo pida):
  `bw delete item <id> --session "$S"` y verificar con `bw list items` que ya no aparece.

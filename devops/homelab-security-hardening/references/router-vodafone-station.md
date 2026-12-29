# Router Vodafone Station (192.168.0.1) — auditoría por UI web

Panel SPA con hash-routes (`#/...`), modo experto. Credenciales dadas por el usuario
(vodafone / misma pass que SSH de los hosts — hallazgo de auditoría: reutilización).

## Rutas de menú (modo experto)

- UPnP: `#/internet/intenet_general` (ojo: "intenet" typo del router) — switch
  `#page_int_general_upnp_switch`, botón `Aplicar` de la sección.
- WPS: `#/wifi/wps` — checkbox `#WPSEnable`, botón `Aplicar`.
- Port mapping: `#/internet/port_mapping` (tabla de reglas; vacía = bien).
- DMZ: `#/internet/dmz` (campo IP vacío = bien).
- DNS/DynDNS: `#/internet/dns_ddns`.
- LAN/DHCP/invitados: `#/settings/lan`.
- WAN (IP pública, DNS del ISP): `#/settings/wan`.
- Firmware: `#/status/about` y pie de cualquier página.

## Automatización con browser tools — pitfalls

- **La sesión caduca rápido**: tras unos minutos redirige a `#/login`. Relogin antes de
  cada tanda de cambios, no solo al principio.
- **Relogin puede lanzar el modal "Un usuario ya ha iniciado sesión"**: buscar dentro de
  `.modal-container` el botón `OK` y clickar; sin eso el login no completa.
- **Asignar `.value` por JS a veces no se registra** (el framework lo sobreescribe y el
  login falla con "usuario o contraseña incorrectos"): usar `fill_input` (teclado real)
  en `#username`/`#password`, no `el.value=...`.
- **Navegar por hash estando logged-out no funciona**: primero login, luego hash.
- **Verificar persistencia con recarga COMPLETA** (`goto_url`), no con cambio de hash:
  un `Aplicar` de UPnP pudo quedar solo en estado local y revertirse tras recarga.
  Re-cargar, re-leer el switch y volver a aplicar si volvió a ON.
- El botón `Aplicar` no es único por página: elegir por `textContent` exacto dentro de
  la sección visible.

## Cambiar la contraseña admin — form en DOS pasos

Botón "Cambiar la contraseña" abre `#change_password_modal` con `#currentPassword`,
`#newpassword`, `#newpasswordRep`. Guardar son DOS clicks distintos:

1. `#password_save_btn` → valida la actual (`api/v1/set_pchk`, pone `pwdatachk=1`).
2. `#savePasswd` → guarda de verdad (`api/v1/set_device`) y expulsa la sesión.

Un solo click no guarda nada: el modal se cierra y parece éxito. Verificar SIEMPRE
relogueando con la contraseña nueva (y comprobando que la antigua ya falla). Generar
la nueva con `secrets` (16 chars, letras+dígitos) y anotarla en memoria esa misma
sesión. El strength checker pide suma 18–30; una pass aleatoria de 16 pasa.

## Verificar UPnP de verdad — SSDP, no solo el switch

El switch de la web puede mentir (estado local o cambio del usuario que no persistió).
Prueba real: M-SEARCH SSDP a `239.255.255.250:1900` desde cualquier host LAN
(`ST: upnp:rootdevice` y `ST: urn:schemas-upnp-org:service:WANIPConnection:1`);
sin respuesta del router = UPnP apagado. El usuario puede reactivarlo entre visitas:
re-verificar en cada re-auditoría, no fiarse del informe anterior.

## DNS LAN ("Servidor DNS local")

En `#/settings/lan`, campo con cuatro inputs `#dns_ip_one..#dns_ip_four` (octetos).
El proxy DNS del propio router (192.168.0.1:53) puede estar muerto (timeout UDP/TCP)
— comprobarlo con `dig @192.168.0.1` antes de decidir: si falla, apuntar la LAN a
AdGuard .102 es arreglo, no solo hardening. Tras Aplicar, verificar resolución desde
la LAN (`dig @192.168.0.102`).

## Qué revisar (checklist router)

1. UPnP ON → desactivar (sin reglas manuales, es la única vía de apertura a Internet).
2. WPS ON → desactivar (fuerza bruta de PIN).
3. Pass admin débil y/o repetida con creds de hosts → rotar (riesgo medio: si se pierde,
   reset físico).
4. WAN pública sin CGNAT → cualquier puerto abierto por UPnP llega de Internet.
5. DMZ y port mapping vacíos; DHCP estático sin reglas; red de invitados con aislamiento.
6. DNS de la LAN → AdGuard .102 (riesgo medio: si AdGuard cae, la LAN se queda sin
   resolución; mantener fallback).

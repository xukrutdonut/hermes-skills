# Firmware updates (fwupd / LVFS) no instalables

Workstation de referencia: Khazad-dum (GEEKOM GT2 Mega, Ubuntu 26.10).

## Diagnóstico en 4 comandos

```bash
fwupdmgr get-devices      # qué hay y con qué problemas
fwupdmgr get-updates      # qué está pendiente (mira el bloque completo, no el head)
fwupdmgr get-history      # estado real de lo instalado: "Requiere reinicio"
journalctl -b -g "firmware" --no-pager | grep -viE "hermes|systemd-run"
```

`fwupdmgr` sale en español: lee los IDs (GUID, versión, `AppstreamId`), no las
etiquetas traducidas, y no mezcles las dos listas de `get-updates` —"Dispositivos
sin actualizaciones disponibles" incluye los bloqueados, no solo los al día.

## Quién notifica en Ubuntu

El aviso lo da el snap **`firmware-updater`** (`firmware-notifier.service` +
timer, arranca en el login). El snap solo notifica: el install lo delega en el
daemon fwupd por D-Bus. Si el aviso no se materializa en el GUI, el camino CLI
funciona y no necesita contraseña en esta máquina (`fwupdmgr update <GUID>`).
Antes de teorizar sobre el sandbox, pide el texto exacto del error de la app o
comprueba con `fwupdmgr update` — el fallo puede ser del snap, no de fwupd.

## UEFI dbx (Secure Boot revocation list)

Es lo que suele anunciarse con urgencia alta en máquinas con Secure Boot
desactivado. Es la firma `org.uefi.dbx2`: se descarga, se marca "Requiere
reinicio" y se aplica en el siguiente arranque, no en caliente.

1. Instala con `fwupdmgr update <GUID del UEFI dbx>`; espera
   "Firmware instalado correctamente".
2. Verifica el stageo sin depender de `sqlite3` (no está instalado):

   ```python
   import sqlite3
   c = sqlite3.connect('/var/lib/fwupd/pending.db')
   print(c.execute('select * from history').fetchall())
   ```

   Debe aparecer una fila con el `.cab` del dbx, `uefi_dbx`, versión antigua y
   nueva, y protocolo `org.uefi.dbx2`.
3. El reinicio se hace cuando al usuario le cuadre: en Khazad-dum hay reinicios
   "pendientes por otro motivo" (pruebas de Wi-Fi/c-states, kernel nuevo) — agrupa
   el del firmware con ellos y no reinicies por iniciativa propia.
4. Tras reiniciar, `fwupdmgr get-devices <GUID> | grep -i versión` debe mostrar la
   versión nueva. Si sigue la antigua, el EFI de fwupd no llegó a la ESP
   (`/boot/efi/EFI/fwupd/fwupdx64.efi`); aplica el dbx a mano con `dbxtool`
   (viene en el paquete `fwupd`) en lugar de repetir el ciclo.

Con Secure Boot desactivado el dbx no aporta seguridad: solo silencia el aviso.
Es seguro aplicarlo porque sin SB activo una entrada mala no impide arrancar.

## "El firmware ha sido bloqueado" / dispositivo no actualizable

Un dispositivo con ese problema en `get-devices` nunca se actualizará por LVFS,
por mucho que se reintente. En el GT2 Mega afecta a `Internal SPI
Controller (BIOS)` y se corresponde con `Candado SPI: Deshabilitado` y `Región
BIOS SPI: Desbloqueado` en `fwupdmgr security`. GEEKOM no publica en LVFS: la
BIOS solo entra por USB con el flasheo del fabricante (ver skill
`geekom-bios-flash`). Díselo al usuario en vez de prometer una actualización.

## Higiene de salida

`journalctl --user` en esta máquina vuelca los scopes `hermes-fg-*` y sepulta el
mensaje útil: usa siempre `journalctl -b -g "<tema>" --no-pager` con filtro
`grep -viE "hermes|systemd-run"`, y no vuelques `snap logs` (pide sudo
interactivo).

# Compilar un kernel de distro con parches propios (Ubuntu/Debian)

Receta para "este bug está arreglado upstream pero no en mi kernel": bajas el
árbol de la MISMA versión que corre, aplicas la serie y produces un paquete
instalable sin tocar el kernel de la distro.

## 1. Fuente

```bash
apt-cache policy linux-source-$(uname -r | cut -d- -f1-2)   # ¿está disponible?
sudo apt install linux-source-7.3.0 fakeroot dpkg-dev libncurses-dev libdw-dev
mkdir -p ~/kernel && cd ~/kernel
tar -xjf /usr/src/linux-source-7.3.0.tar.bz2      # ~1,8 GB, ~30 s
```

El paquete `linux-source-<ver>` es el árbol real de la distro (con sus
parches), no un vanilla: por eso los parches aplican con el contexto
correcto. Trae los headers de build incluidos en el mismo árbol.

## 2. Aplicar la serie EN ORDEN

```bash
cd ~/kernel/linux-source-7.3.0
for p in 0001-*.patch 0002-*.patch 0003-*.patch; do patch -p1 --forward -i "$p"; done
find . -name '*.rej'    # debe estar vacío
```

**Pitfall que cuesta media hora:** un `patch --dry-run` individual de cada
parche da falsos `hunk FAILED` en los parches 2..N — están generados sobre el
árbol con el parche anterior ya aplicado. Aplica en secuencia y comprueba
solo `.rej`; los `offset -N lines` son normales y no son error.

Verificación de que el cambio está de verdad dentro:
`grep -rn "<nombre de la WA o función nueva>" drivers/gpu/drm/xe/`.

## 3. Config y build

```bash
cp /boot/config-$(uname -r) .config
# MODULE_SIG_ALL rompe el build: ver pitfall abajo
./scripts/config --disable MODULE_SIG_ALL \
  --set-str SYSTEM_TRUSTED_KEYS "" --set-str SYSTEM_REVOCATION_KEYS ""
make olddefconfig
make -j$(nproc) bindeb-pkg LOCALVERSION=-<sufijo> KDEB_PKGVERSION=<ver><sufijo>-1
```

- `KDEB_PKGVERSION` **distinto** del de la distro o dpkg choca con el paquete
  oficial del mismo número. `LOCALVERSION` decide el `uname -r` y la ruta de
  módulos (aquí quedó `7.3.0-arlwa`), y de paso separa el árbol de módulos.
- Config de distro = ~19 000 objetos, ~30-40 min con 16 hilos; el `.config`
  grande es normal, no recortes módulos ni lo intentes con `localmodconfig`
  salvo que sepas qué dispositivos necesita la máquina.

### Pitfall: el build muere en `certs` (Error 2)

`CONFIG_MODULE_SIG_ALL=y` exige firmar todos los módulos con una clave que
el empaquetado de la distro genera fuera de este árbol; el build aborta en
`make[5]: *** [scripts/Makefile.build:551: certs] Error 2` sin más pista.
Con Secure Boot desactivado (`mokutil --sb-state`), desactivar la firma es la
solución limpia. Si Secure Boot está activo, hay que firmar con
`CONFIG_MODULE_SIG_KEY` propio + `mokutil --import`; no lo desactives a ciegas.

### Pitfall: el paquete `-dbg` se come el tiempo restante

`bindeb-pkg` comprime con xz el paquete de debug (varios GB) en un solo hilo:
20-40 min después de que el `linux-image-*.deb` ya esté listo. Si no depuras
con gdb, mata el árbol (`kill <pid del make>`) cuando
`ls ~/kernel/*.deb` muestre image + headers y sigue con esos dos.

### Pitfall: matar el build con `pkill -f` te mata a ti mismo

`pkill -f "dpkg-deb ... linux-image-*-dbg"` lanzado por SSH coincide con la
**propia línea de comando del ssh**, que contiene el patrón: la sesión muere
con SIGTERM (exit -15) y parece que algo se rompió. Mata por PID capturado
antes (`pgrep -f ... | head -1`), o usa un patrón que no aparezca en tu
comando.

### Lanzar el build sin quedarte colgado

`setsid nohup make ... > ~/kernel/build.log 2>&1 < /dev/null &` deja el ssh
colgado esperando el canal aunque el build siga bien. No lo interpretes como
fallo: comprueba desde una **conexión nueva** (`pgrep -c make`, `tail` del log,
`grep -c "error:"`).

## 4. Instalar y dejar el arranque listo

```bash
sudo dpkg -i ~/kernel/linux-image-<rel>_*.deb ~/kernel/linux-headers-<rel>_*.deb
# NO instales el linux-libc-dev del build: sustituye el de la distro
sudo grep menuentry /boot/grub/grub.cfg | head -4   # ¿sale arriba el nuevo?
```

`GRUB_DEFAULT=0` apunta al primer `menuentry`, así que el kernel recién
instalado pasa a ser el de arranque por defecto tras el `update-grub`
automático. Deja los debs en `~/kernel/` por si hay que reinstalar y confirma
que el módulo lleva el cambio: `strings /lib/modules/<rel>/kernel/drivers/gpu/drm/xe/xe.ko | grep -c <WA>`.

El reinicio no es negociable y no es tuyo: si hay sesión gráfica abierta,
pregunta antes. El rollback es elegir la entrada anterior en GRUB.

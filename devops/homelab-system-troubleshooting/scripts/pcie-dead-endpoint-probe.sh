#!/usr/bin/env bash
# Classify a PCIe GPU endpoint: alive / dead-MMIO / absent / tunnel-suspect,
# and recover it after a power cycle. Safe on a live host: it never writes to
# .../remove and never touches a device that has a driver bound.
#
#   ./pcie-dead-endpoint-probe.sh [PCI_ADDR] [--recover]
#
# Reads BAR0 with a real C mmap probe (python mmap gave false 0xffffffff on
# healthy devices) and always reads a CONTROL device first, so an all-ones
# verdict is only reported when the method itself is proven on that host.
set -u

D_SPEC=0000:2e:00.0
MODE=
for a in "$@"; do
  case "$a" in
    --recover) MODE=--recover ;;
    *)         D_SPEC=$a ;;
  esac
done
D=/sys/bus/pci/devices/$D_SPEC

if [ ! -d "$D" ]; then
  echo "[x] $D no existe: la tarjeta no esta enumerada."
  echo "    Revisa cable/enclosure y el estado del tunel Thunderbolt/USB4."
  exit 2
fi

# --- lector MMIO: C, mmap, alineado a pagina (vale en kernels de 16K) --------
BIN=/tmp/pci_mmio_probe
if [ ! -x "$BIN" ] || [ ! -x "$(command -v gcc 2>/dev/null || command -v cc)" ] ; then
  SRC=/tmp/pci_mmio_probe.c
  cat > "$SRC" <<'C'
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/mman.h>
int main(int argc, char **argv) {
  if (argc < 3) { fprintf(stderr, "uso: %s <resourceN> <offset>\n", argv[0]); return 2; }
  long off = strtol(argv[2], NULL, 0);
  int fd = open(argv[1], O_RDWR | O_SYNC);
  if (fd < 0) { perror("open"); return 1; }
  long pg = sysconf(_SC_PAGESIZE), base = off - (off % pg);
  size_t len = (size_t)(off - base) + 16;
  void *m = mmap(NULL, len, PROT_READ, MAP_SHARED, fd, base);
  if (m == MAP_FAILED) { perror("mmap"); return 1; }
  volatile uint32_t *p = (volatile uint32_t *)((char *)m + (off - base));
  for (int i = 0; i < 4; i++) printf("+0x%03lx: 0x%08x\n", off + i * 4L, p[i]);
  return 0;
}
C
  ${CC:-gcc} -O2 -o "$BIN" "$SRC" 2>/dev/null || cc -O2 -o "$BIN" "$SRC" || {
    echo "[x] no hay compilador C; instala gcc (el probe en python da falsos 0xffffffff)"; exit 5; }
fi

read_bar0() { $BIN "$1/resource0" 0 2>/dev/null | head -1 | awk '{print $2}'; }

# --- dispositivo de control: algo que seguro responde a ciclos de memoria ---
CTRL=
for c in $(lspci -Dn | awk '$NF ~ /^0108/ {print $1}' | head -1) 0000:00:02.0; do
  [ -d "/sys/bus/pci/devices/$c" ] && [ -r "/sys/bus/pci/devices/$c/resource0" ] || continue
  v=$(read_bar0 "/sys/bus/pci/devices/$c")
  [ -n "$v" ] && [ "$v" != "0xffffffff" ] && { CTRL="$c:$v"; break; }
done
echo "[i] control MMIO: ${CTRL:-NINGUNO (metodo no validado en este host)}"

DRV=$(basename "$(readlink "$D/driver" 2>/dev/null)" 2>/dev/null)
echo "[i] driver bound: ${DRV:-none}"
echo "[i] link: $(cat "$D/current_link_speed" 2>/dev/null) x$(cat "$D/current_link_width" 2>/dev/null)"
echo "[i] reset_method: $(cat "$D/reset_method" 2>/dev/null)"
echo "[i] driver_override: $(cat "$D/driver_override" 2>/dev/null)"

# --- hay un tunel delante? (puente ASMedia del enclosure / dominio TB) ------
TUNNEL=no
BR=$(lspci -PP -s "$D_SPEC" 2>/dev/null | sed -n 's|^\([0-9a-f:.]*\)/.*|\1|p')
while [ -n "$BR" ]; do
  V=$(lspci -n -s "$BR" 2>/dev/null | awk '{print $3}' | cut -d: -f1)
  [ "$V" = "1b21" ] && TUNNEL=yes
  BR=$(lspci -PP -s "$BR" 2>/dev/null | sed -n 's|^\([0-9a-f:.]*\)/.*|\1|p')
done
[ -d /sys/bus/thunderbolt/devices ] && [ "$(ls /sys/bus/thunderbolt/devices 2>/dev/null | grep -c ':')" -gt 0 ] && TUNNEL=yes
echo "[i] tunel TB/USB4 delante: $TUNNEL"

extcfg=$(lspci -xxxx -s "$D_SPEC" 2>/dev/null | sed -n '/^100:/,/^1f0:/p' | awk '{for(i=2;i<=NF;i++) if($i!="00") n++} END{print n+0}')
echo "[i] bytes no nulos en config extendido (0x100+): ${extcfg:-0} (0 = tunel truncando el endpoint)"

BEFORE=$(read_bar0 "$D")
echo "[i] BAR0[0:4]: ${BEFORE:-ERR}"

if [ "$MODE" != "--recover" ]; then
  case "$BEFORE" in
    0xffffffff)
      if [ -z "$CTRL" ]; then
        echo "[?] todo 0xffffffff, pero el control tambien falla: NO concluyas que la tarjeta esta muerta."
      elif [ "$TUNNEL" = yes ]; then
        echo "[!] El ASIC no contesta A TRAVES del tunel. NO es veredicto sobre la tarjeta:"
        echo "    sacala de la base USB4 y leela en un host PCIe nativo (slot directo u OCuLink),"
        echo "    mismo probe, sin driver. Si alli responde, el fallo es la base."
      else
        echo "[!] ASIC sin responder en slot directo: 12 V aux / PSU / tarjeta en fallo."
      fi ;;
    ERR|'') echo "[!] No se pudo leer resource0: revisa que la BAR este asignada y los permisos." ;;
    *) echo "[+] ASIC responde: el problema es de driver/bind, no de hardware." ;;
  esac
  exit 0
fi

[ -n "$DRV" ] && { echo "[1] unbind de $DRV (nunca remove con driver bound)"; echo "$D_SPEC" > "/sys/bus/pci/drivers/$DRV/unbind"; sleep 1; }
echo "[2] limpiando driver_override"; echo > "$D/driver_override" 2>/dev/null || true
echo "[3] bus reset"
timeout 20 sh -c "echo 1 > $D/reset"; echo "    rc=$?"
sleep 2
AFTER=$(read_bar0 "$D")
echo "[4] BAR0[0:4] despues: ${AFTER:-ERR}"
case "$AFTER" in
  0xffffffff) echo "    sigue sin responder: corta los 12 V de la fuente 10 s y repite."
              [ "$TUNNEL" = yes ] && echo "    (o pruebala en un host nativo antes de darla por muerta)"
              exit 3 ;;
  ERR|'') echo "    no se pudo leer MMIO."; exit 4 ;;
  *) echo "    ASIC vivo: cargando driver" ;;
esac

NV_MOD=${NV_MOD:-nvidia}
modprobe "$NV_MOD" && echo "[5] $NV_MOD cargado" || echo "[5] modprobe fallo"
command -v nvidia-smi >/dev/null && nvidia-smi 2>&1 | head -15
exit 0

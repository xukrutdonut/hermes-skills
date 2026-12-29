# Diagnóstico de "problemas de conexión ethernet" en un host Linux

Caso Khazad-dum: `br0` sobre `enp172s0` (driver `igc`, Intel I226-V, PCI 8086:125C),
segunda NIC `enp173s0` igual, router Vodafone en `.1`. El usuario solo dice
"hay problemas con la conexión ethernet": separa primero **host vs infraestructura**
y no cambies nada hasta tener la medida.

## 1. Estado base (todo en una tacada)

```bash
ip -br a; ip r; nmcli -t -f DEVICE,TYPE,STATE,CONNECTION device
for i in enp172s0 enp173s0 br0; do ip -s link show $i | tail -4; ethtool $i | grep -Ei 'speed|duplex|link detected'; done
```

- `enp173s0` en `DOWN`/`unavailable` = **sin cable**, no avería. Su perfil
  `netplan-enp173s0` (manual 192.168.0.100/24, sin gateway) es irrelevante.
- Muchos `veth*`/`br-*` (docker0, br-reev…) son normales.

## 2. Aislar la infraestructura: el patrón de picos al router NO es la NIC

```bash
for h in 192.168.0.1 192.168.0.105 192.168.0.101 192.168.0.193; do ping -c 15 -i 0.3 -W 1 $h | tail -2; done
```

Si todos los hosts LAN responden en <1 ms y **solo el gateway `.1`** da
min 3 ms / avg ~70 / max ~300 ms con **un pico cada ~4 paquetes (~1 s)**:
pinguea el router desde otro host (`ssh -o BatchMode=yes arkantu@192.168.0.105 'ping …'`).
Si se reproduce igual, es el **router respondiendo a ICMP con lentitud periódica**
(y enruta igual de lento hacia Internet), no la tarjeta del host. No perseguirlo
ni tocar la NIC, ni descartar carga local por él (el histograma de latencia
sirve para otra cosa: ver §5).

## 3. Cortes reales: buscar `NIC Link is Down` en el journal

```bash
journalctl -b --no-pager -k | grep -E 'NIC Link|entered (blocking|disabled|forwarding) state'
journalctl --no-pager -k --since '-7 days' | grep -c 'NIC Link is Down'
```

Contexto del journal: las líneas `[UFW BLOCK]` de .101/.102/.193 dominan `-k` y
el filtro por `igc|enp17` arrastra falsos positivos: filtra por `'NIC Link'`
o `br0: port`.

## 4. Lecturas que exigen root (pkexec en Khazad-dum; `sudo -n` falla)

`ethtool` sin root devuelve `netlink error: Operation not permitted` y
"Supported link modes: solo 10baseT/Half" — **no es que la NIC no tenga 2.5G**.
Usa `pkexec ethtool enp172s0`, `pkexec ethtool -S enp172s0 | grep -Ei 'error|drop|miss'`,
`pkexec lspci -vv -s ac:00.0 | grep -E 'LnkCap|LnkCtl|LnkSta'`.

Qué mirar en un I226-V / `igc` que hace flaps de 2–17 s:

- `Supported link modes … 2500baseT/Full` pero link a `1000Mb/s` → puerto del
  router o cable a 1G (no es avería; el link partner anuncia EEE 2500baseT).
- **`LnkCtl: ASPM L1 Enabled` en los dos igc**: activado en Khazad-dum (dic-2026).
  En I225/I226 la combinación `igc` + ASPM L1 es candidata conocida a caídas de
  link/pérdida; EEE ya está deshabilitado en nuestro lado
  (`ethtool --show-eee`). **Candidata a fix pendiente de verificar** — no
  declararla curada sin un test de horas: udev rule o `setpci` limpiando los
  bits ASPM de `LnkCtl` (cap+0x10) o `pcie_aspm=off` en GRUB.
- `rx_errors/tx_errors/rx_crc_errors/rx_missed_errors/tx_timeout_count` en
  `ethtool -S` a 0 → descarta cable/PHY/SFP; el link caído es el PHY
  renegociando (`NIC Link is Down` sin errores).
- `tc -q` / `tc -s qdisc show dev <nic>`: mq + fq_codel por defecto, sin shaping.
- `br0` tiene `accept_ra=0` y sin IPv6 global → no culpar a IPv6 de lentitud.

## 5. Antes de actuar, pregunta el síntoma

"Problemas de ethernet" puede ser cortes, lentitud, o **otro equipo/cable**.
Con las medidas de §1–§4 delante, pregunta qué nota el usuario y si es en esa
máquina; un link estable durante horas con 0 errores y los picos del router
explicados no es algo que se arregle tocando la NIC a ciegas.

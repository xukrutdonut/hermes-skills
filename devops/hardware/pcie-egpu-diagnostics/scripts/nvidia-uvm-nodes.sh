#!/bin/sh
# Crea /dev/nvidia-uvm y /dev/nvidia-uvm-tools tras cargar nvidia_uvm.
#
# Necesario cuando el driver NVIDIA se instaló sin nvidia-modprobe: las udev
# rules de NVIDIA dependen de ese binario para crear estos nodos, así que
# nvidia-smi funciona (no usa uvm) pero cualquier init de CUDA falla.
#
# Instalación permanente:
#   install -m755 nvidia-uvm-nodes.sh /usr/local/sbin/nvidia-uvm-nodes
#   echo nvidia-uvm > /etc/modules-load.d/nvidia-uvm.conf
#   unidad oneshot: After=systemd-modules-load.service,
#                   Before=display-manager.service, WantedBy=sysinit.target
#   systemctl daemon-reload && systemctl enable --now nvidia-uvm-nodes.service
#
# Verificación: ls -l /dev/nvidia-uvm  y  torch.cuda.is_available()
set -e
modprobe nvidia_uvm 2>/dev/null || true

if [ -r /proc/devices ]; then
    MAJ=$(awk '/nvidia-uvm$/ {print $1}' /proc/devices)
    if [ -n "$MAJ" ]; then
        [ -e /dev/nvidia-uvm ] || mknod -m 666 /dev/nvidia-uvm c "$MAJ" 0
        [ -e /dev/nvidia-uvm-tools ] || mknod -m 666 /dev/nvidia-uvm-tools c "$MAJ" 1
    fi
fi
exit 0

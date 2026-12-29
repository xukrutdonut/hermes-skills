/* pci_mmio_probe.c - lee MMIO de una BAR sin cargar driver.
 *
 * Compilar:  gcc -O2 -o mmio pci_mmio_probe.c
 * Uso:       sudo ./mmio /sys/bus/pci/devices/0000:2e:00.0/resource0 [offset]
 *
 * Por que no vale dd ni un one-liner de Python:
 *  - read() sobre un resourceN de BAR de memoria devuelve EIO en Linux por
 *    diseno (solo los recursos de puertos E/S son legibles); hay que mapear.
 *  - un mmap hecho a ojo puede devolver 0xffffffff para TODOS los dispositivos,
 *    incluidos los que funcionan. VALIDA siempre el metodo contra un control:
 *      NVMe  -> resource0 + 0 es el registro CAP, siempre distinto de cero
 *      iGPU  -> lectura sana (0x00000000 en la Arc)
 *    Si el control tambien da 0xffffffff, el probe esta roto: no la tarjeta.
 *
 * Interpretacion del valor de la tarjeta:
 *   0xffffffff = sin completion del TLP: el ASIC no contesta a memoria
 *                (BAR sin programar, o core sin alimentacion auxiliar).
 *   cualquier otra cosa = el ASIC responde; sigue por driver/firmware.
 */
#include <stdio.h>
#include <stdlib.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/mman.h>
#include <errno.h>
#include <string.h>

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "uso: %s <resourceN> [offset]\n", argv[0]);
        return 2;
    }
    long off = (argc > 2) ? strtol(argv[2], NULL, 0) : 0;

    int fd = open(argv[1], O_RDONLY | O_SYNC);
    if (fd < 0) { printf("open: %s\n", strerror(errno)); return 1; }

    long page = off & ~0xFFFL;
    void *p = mmap(NULL, 0x1000, PROT_READ, MAP_SHARED, fd, page);
    if (p == MAP_FAILED) { printf("mmap: %s\n", strerror(errno)); close(fd); return 1; }

    volatile unsigned int *q = (volatile unsigned int *)((char *)p + (off - page));
    for (int i = 0; i < 4; i++)
        printf("+0x%03lx: 0x%08x\n", off + i * 4, q[i]);

    munmap(p, 0x1000);
    close(fd);
    return 0;
}

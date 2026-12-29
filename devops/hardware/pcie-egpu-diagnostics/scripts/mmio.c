/* Lee registros MMIO de una BAR PCIe por mmap.
 *
 * read()/dd sobre /sys/bus/pci/devices/<bdf>/resourceN NO sirve: esos atributos
 * solo soportan mmap y read() devuelve EIO siempre, incluso en tarjetas sanas.
 *
 * Uso:  ./mmio /sys/bus/pci/devices/0000:2e:00.0/resource0 0x1000
 * Necesita root.
 *
 * COMPRUEBA SIEMPRE la sonda contra un dispositivo sano (registro CAP de un
 * NVMe o BAR0 de la iGPU) antes de concluir que el sospechoso está muerto.
 */
#include <stdio.h>
#include <stdlib.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/mman.h>
#include <errno.h>
#include <string.h>

int main(int argc, char **argv) {
    if (argc < 2) { fprintf(stderr, "uso: %s <resourceN> [offset]\n", argv[0]); return 2; }
    long off = (argc > 2) ? strtol(argv[2], NULL, 0) : 0;
    int fd = open(argv[1], O_RDONLY | O_SYNC);
    if (fd < 0) { printf("open: %s\n", strerror(errno)); return 1; }
    long page = off & ~0xFFFL;
    void *p = mmap(NULL, 0x1000, PROT_READ, MAP_SHARED, fd, page);
    if (p == MAP_FAILED) { printf("mmap: %s\n", strerror(errno)); close(fd); return 1; }
    volatile unsigned int *q = (volatile unsigned int *)((char *)p + (off - page));
    for (int i = 0; i < 4; i++) printf("+0x%03lx: 0x%08x\n", off + i * 4, q[i]);
    munmap(p, 0x1000);
    close(fd);
    return 0;
}

/* Réplica Linux de bios-menu-tools V1.0 (GEEKOM GT2 Mega) — exacta al IL descompilado.
 * Desbloquea el menú oculto de la BIOS escribiendo en el banco CMOS extendido.
 *   Out32(0x72, 0x20); Delay(5); Out32(0x73, 0xAA);
 * Puertos 0x72/0x73 = par índice/datos RTC-CMOS (extendido).
 * Uso: gcc -O2 -o unlock unlock-cmos.c && sudo ./unlock
 */
#include <stdio.h>
#include <sys/io.h>
#include <unistd.h>

int main(void){
    if(ioperm(0x72, 2, 1) != 0){ perror("ioperm"); return 1; }
    outb(0x20, 0x72);      /* índice: registro CMOS extendido 0x20 */
    usleep(5000);          /* Delay(5) ms */
    outb(0xAA, 0x73);      /* dato: firma de menú oculto AMI */
    ioperm(0x72, 2, 0);
    printf("OK: registro CMOS 0x20 = 0xAA. Reinicia y entra en BIOS con Del.\n");
    return 0;
}

# Ingeniería inversa de tools .NET desde Linux (sin Windows)

Los tools de unlock/firmware de GEEKOM son ensamblados .NET (PE32 `Mono/.Net assembly`) — su lógica
está en IL compilado, descompilable en Linux. El .NET de arranque ES accesorio: el *qué* hace está en
el código managed (`inpout32.dll` es solo el canal nativo del acceso a E/S).

## Entorno RE
extraer a un árbol propio y crear un venv aislado (el python del sistema está externally-managed;
`pip install` directo falla con PEP 668):

```bash
mkdir -p /tmp/rev && cp -a <BiosTools>/. /tmp/rev/
python3 -m venv /tmp/rev/venv
/tmp/rev/venv/bin/pip install dncil dnfile
```

## Extraer las cadenas literales (#US heap)
Las cadenas de texto del código (`Win32_BIOS`, `shutdown -r -f -t 0`, el mensaje de éxito...) dan la
intención. Leer el heap `#US` crudo del archivo en `file_offset`+`sizeof()` (en dnfile `sizeof` es
MÉTODO, no atributo; `streams.get(b"#US")` no es iterable). Los blobs van `[longitud UTF-16][string][0]`;
la API `get(offset)` no sirve para volcar todo — leer los bytes con un `open()` propio y parsear.

## Desensamblar el IL de un método
`dncil` necesita un reader, no un rva: `CilMethodBodyReaderBytes(bytes)` + `CilMethodBody(reader)`. Obtener
los bytes del cuerpo con `pe.get_section_by_rva(rva).get_data(rva, 0x2000)`.

```python
import dnfile
from dncil.cil.body.reader import CilMethodBodyReaderBytes
from dncil.cil.body import CilMethodBody
pe = dnfile.dnPE(path)
md = list(pe.net.mdtables.MethodDef)   # name -> (índice, rva), rva en int(m.Rva)
rva = ...
data = pe.get_section_by_rva(rva).get_data(rva, 0x2000)
body = CilMethodBody(CilMethodBodyReaderBytes(data))
for i in body.instructions:
    print(f"{i.offset:04x}: {i.opcode.name:12} {i.operand}")
```

## Leer la IL — el patrón
Buscar el handler del botón de acción (p.ej. `button_ShowBiosMenu_Click`): ahí está la secuencia
ordenada de escrituras. En tools de unlock de BIOS suele reducirse a `Out32(<puerto>, <valor>)` con
objetivos clásicos en el rango CMOS (0x70/0x72 = índice, 0x71/0x73 = dato). Resolver los tokens de
string (`ldstr token(0x70000XXX)` → offset en #US) con `us.get(off & 0xFFFFFF)`.

Los P/Invoke (`Out32`, `Inp32`, `IsInpOutDriverOpen`) están con `Rva=0` y `ImplFlags` forward — el método
managed que los llama (p.ej. `button_ShowBiosMenu_Click`) tiene la secuencia real: posiciona los
esperandos (`ldc.i4` puerto / `ldc.i4` valor) antes de cada `call`.

## Verificar la escritura
Si el objetivo es un byte en CMOS, replicar con `ioperm`+`outb` (root) y leer de vuelta con `inb` tras
seleccionar el registro de nuevo — confirmar el valor, no darlo por hecho.

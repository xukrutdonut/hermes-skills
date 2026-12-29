# Bench por flujo de trabajo (V100) y convención del repo de benchmarks

Decidir qué modelo/motor sirve para el usuario NO es tok/s de decode puro: su carga real
es (1) análisis de documentos largos de una biblioteca PDF (Zotero: prefill pesado +
extracción estructurada), (2) edición de repositorios GitHub existentes (contexto de
código + emitir un diff válido), y algo de programación. Para esa carga, el coste
dominante es el PREFILL de decenas de miles de tokens, no el decode de cadena corta.
Un bench que solo mida pp512/4096 deja invisible la ventaja real del contexto largo.

## Los 3 casos del bench de flujo (genéricos, reproducibles)

1. **Análisis de documento largo** — pegar un tramo de un texto de referencia (~16-19k
tokens de prefill) y pedir extracción estructurada en JSON estricto (lista de
entradas con campos). Mide: latencia total + formato JSON. El prefill domina.
2. **Edición de repo existente** — concatenar un archivo de código + una instrucción de
cambio concreta; pedir un diff exacto. Mide: latencia + que emita `--- / +++` bien
formado sin alucinar símbolos.
3. **Consulta puntual** — pregunta corta de dominio, respuesta concisa. Mide decode.

La plantilla vive publicada en el repo; se reproduce contra cualquier endpoint
OpenAI-compatible pasando la URL como argumento. El MODO de medir (prefill largo +
throughput por lotes `--prefill-batch-tokens`, no pp512 sintético) es lo que refleja el
trabajo real.

## RS vs ninfer en la V100: trade-off por carga, no un ganador único

- **RS gana PREFILL por goleada** (Qwen3.6-35B: 1721/2730 tok/s vs ninfer 284-766): porque
todo cabe en VRAM (residencia 100%, 0 swaps) + NVRTC compila kernels a la geometría exacta
+ chunked prefill por lotes. Es consecuencia de su gestión de expertos residentes, no un
objetivo aparte.
- **ninfer gana DECODE** (~130 vs ~110 tok/s).
- Elección por carga: **arranque de contexto / prefill de documentos largos → RS; decode
sostenido / generación larga → ninfer.** No declarar "X es más lento" sin separar decode
y prefill, y sin usar el motor correcto para cada uno.

Matiz: el prefill bajo de ninfer (284-766) era del motor viejo; el ninfer nuevo añade
`--prefill-batch-tokens` y GEMMs de prefill más anchos para acortarlo — volver a medir
antes de confiar en cifras antiguas.

## Convención del repo xukrutdonut/v100-benchmarks

- **Un subdirectorio por motor** (`workflow/`, `rustingstrata/`, y carpetas históricas).
- **QUITAR obsoletos y dejar nota explicativa**: las carpetas de motores retirados
(1Cat, Lapilli, jimmymax) se eliminan; en README raíz queda una nota de "se probó, por
qué se descartó", coherente entre motores. El repo refleja el estado actual, no un museo.
- **Anonimizar SIEMPRE el material real**: no nombres de fichero de la biblioteca del
usuario (p.ej. un título de manual de dismorfología), no rutas `/home/<user>/`, no
nombres de repos privados. Sustituir por placeholders genéricos (`manual_de_referencia`,
`codigo_muestra.py`). El texto clínico genérico y el código de muestra van SANITIZADOS
(revisar cabeceras, variables con nombres de PDF, y la línea de autor/copyright antes
de commitear a un repo público).
- El script de bench se hace PORTABLE (ruta base relativa al dir del repo / env var), no
con rutas absolutas del host, para que sea reproducible sin exponer el sistema.
- Mantener la rama por defecto consistente (`main`), no dos ramas divergentes
(`master` + `main`): unificar a una antes de dejar público el repo.
- El repo v100-benchmarks es PÚBLICO; hacerlo privado/publico consciente: GitHub oculta
privados con 404 fuera de sesión — "no existe" ≠ no existe.
- Cada bench nuevo deja: JSON crudo(s) + un `<modelo>-rs<ver>.md` con tabla, condiciones y veredicto en el
  subdir del motor; si cambia el veredicto, actualiza también la bala del README raíz y
  `COMPARATIVO.md`. Commit y push a `main` sin pedir confirmación (preferencia del usuario).

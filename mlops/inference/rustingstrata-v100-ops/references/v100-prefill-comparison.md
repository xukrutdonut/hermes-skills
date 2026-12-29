# Prefill en V100: cifras publicadas vs. lo que da esta tarjeta

Para decidir "¿merezco cambiar de engine para mejorar prefill?" hay dos cosas que separar: la
diferencia entre motores a igualdad de tarjeta, y la diferencia de reloj/potencia entre tarjetas.
En una V100-PCIE capada por potencia la segunda domina con mucho.

## Tabla de referencia (V100-SXM2-32GB, Qwen3.5-35B-A3B, MTP y speculative OFF, concurrencia 1, 64 tok)

Publicada por volta-forever en su README como comparación de engines en Volta. Prefill / decode:

| Engine | CUDA 12 nativo | CUDA 13 + volta-forever |
|---|---:|---:|
| Strata (RustingStrata) | 1.968,80 / 105,19 | 2.000,00 / 109,13 |
| SGLang | no arranca | 2.010,01 / 79,55 |
| vLLM (1Cat, CUDA 12.8) | 1.443,33 / 76,09 | 1.449,98 / 80,23 |
| llama.cpp | 494,57 / 101,27 | 1.089,57 / 101,11 |
| NInfer (build CUDA 13) | no arranca | 556,51 / 117,08 |
| FreeToken | no arranca | 905,68 / 108,75 |
| ZML / LLMD | no arranca | 774,63 / 50,16 |
| TensorFold | no arranca | 462,85 / 57,65 |

Lecturas que valen:
- **Ningún engine pasa de ~2.010 tok/s de prefill a prompt corto en una V100 SXM2.** Cualquier cifra
  declarada muy por encima de eso (p.ej. 4.500 tok/s) exige explicación aparte: otra tarjeta (SXM2 a 300 W
  y ~1.530 MHz frente a PCIE a 120 W y ~937 MHz ya es factor ~2,4), tokens ya cacheados contados como
  prefill, o un prompt con estructura que el lookup/speculative se salta.
- **NInfer es el mejor decode sin speculative (117,08)**, pero su peor prefill (556) es de otro build; no
  extrapolar entre columnas.
- **llama.cpp duplica prefill al pasar por volta-forever** (494 → 1.089) sin perder decode: es el camino
  corto validado para NVFP4 en Volta, porque CUDA 13 dejó de emitir sm_70.
- Strata rinde igual nativo que traducido: para esta tarjeta no hay nada que ganar por la capa de
  compatibilidad, solo por sus opciones.

## Normalizar antes de atribuir una ventaja al motor

```
tok/s_esperado ≈ medido × 1530 / clock_actual_sm
```

Ejemplo medido en esta tarjeta: 1.535 tok/s a 937 MHz ⇒ ~2.500 a plena frecuencia. Si el número
normalizado ya cae bajo el techo publicado, el motor no tiene nada que rascar y la palanca es térmica,
de potencia o de tamaño de prompt.

El prefill cae con la longitud del prompt por la atención O(n²): en esta V100, mismo modelo y flags,
1.535 tok/s a 5k, 1.552 a 21k y 936 a 84k. Citar siempre a qué longitud corresponde cada cifra.

## Protocolo A/B entre motores (misma tarjeta, mismo prompt)

1. Fija el prompt: secuencia de líneas numeradas que NO se repitan (la repetición dispara
   suffix/ngram/caché y mide otra cosa), `max_tokens=1`, `temperature=0`.
2. Corre el motor A y lee el prefill del propio motor (`/api/stats.recent` en RS), no el wall time.
3. Anota `nvidia-smi --query-gpu=clocks.sm,temperature.gpu,power.draw,power.limit` en el mismo instante.
4. Los dos motores NO caben a la vez en 32 GB: para el primero antes de arrancar el segundo, y no
   compares un run con el otro residente en VRAM (expertos expulsados = decode y prefill a la mitad).
5. Compara mismo modelo y misma cuantización cuando la pregunta es "motor"; con modelos distintos el
   número es "modelo + motor" y no sirve para decidir una migración.

## Avisos sobre cifras de terceros

- Un vídeo/README que declare prefill de varios miles de tok/s en "1× V100" sin decir PCIE o SXM2 y sin
  reloj ni potencia no es comparable: pide o deduce el modelo de tarjeta antes de prometerlo aquí.
- Los corpus sintéticos que repiten un patrón corto inflan la aceptación del speculative y, de paso, el
  prefill efectivo: el tok/s de un bench de código repetido no se traslada a prosa o a PDF real.

# Descargar artefactos grandes a la V100 (.ninfer/.gguf de 8-55 GB)

Reglas de la seccion "Free disk before downloads" de SKILL.md, ampliadas con lo aprendido al bajar
varios artefactos de un golpe (2026-11-28).

## Velocidad: aria2 vence a hf download

- `hf download` es lento para un blob grande (>10 GB): baja ~0.5-2 MB/s y materializa el fichero en
  `--local-dir` solo al COMPLETAR (el resto del tiempo esta en `.cache`, no en el destino).
- Para artefactos grandes usa `aria2c -c -x8 -s8 -k1M` contra el `resolve/main/<file>` publico. Los
  repos de peso de ninfer (neroued, WarlaxZ, unsloth, ggml-org) son PUBLICOS: no hace falta token;
  la URL se obtiene con `HfApi().model_download_url` o `https://huggingface.co/<repo>/resolve/main/<f>`.

## `-x16` rompe el DNS de este host

16 resoluciones concurrentes a `us.aws.cdn.hf.co` caducan y aria2 muere (`Name resolution ... failed`)
sin escribir un byte. Usar `-x8 -s8 --async-dns=false --max-tries=50 --retry-wait=10`.

## Una sola aria2 a la vez por directorio

Dos `aria2c` sobre ficheros del mismo dir se pisan los `.aria2` y dejan ficheros dispersos a medias.
`killall aria2c`, `rm -f *.ninfer.aria2`, relanzar de uno en uno; `-c` retoma desde el `.aria2`.
Multi-fichero = `aria2c -i urls.txt` (un URL por linea), NO la expansion posicional de array en
subshell background (entrega solo el primer URL).

## Supervivencia a reinicios del host

- Un reboot del host mata TODAS las descargas en vuelo, nohup incluido: el proceso muere con la
  sesion. Los `.incomplete` se conservan en disco persistente (`/mnt/data`) y `hf download`/`aria2 -c`
  los retoman al relanzar — pero NO se relanzan solos.
- Si el host se va a reiniciar a mitad de una descarga grande: relanzar la descarga AL VOLVER (nunca
  asumir reanudacion automatica), o advertir al usuario de que un reinicio rompe el progreso. Tras un
  reboot los `.incomplete` pueden verse a 0 bytes al arrancar de nuevo — es re-chequeo de HF, no
  perdida real.

## Verificacion

- Progreso real = `stat -c %b` x 512 (aria2 `--file-allocation=none` deja el fichero con tamano final
  desde el minuto 1, disperso). Un `.incomplete` que no crece = via estancada.
- `pkill -f '^/usr/bin/aria2c'` para matar aria2 mudo; NUNCA `pkill -f 'aria2c -c -x8'` (casa con la
  cmdline del shell de Hermes y lo mata). Idem con `hf download`: no matar el patron que casa con el
  comando propio en el que va el pkill, solo un hf ajeno.
- sha256 contra el `SHA256SUMS` del MISMO repo/commit antes de servir; si falla, bajar entero a
  `<f>.part` y `mv` solo tras verificar (reanudar sobre disperso da talla correcta y sha malo).

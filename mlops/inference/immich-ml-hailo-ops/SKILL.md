---
name: immich-ml-hailo-ops
description: Use when operating the Immich ML worker on Hailo-8L (.80).
category: mlops
---

# Immich ML on Hailo-8L (.80)

Immich v4 (swarm .105, :2283) apunta al worker con `IMMICH_CONFIG_MACHINE_LEARNING_URLS=http://192.168.0.80:3004` en server y microservices: v4 ignora la variable antigua `MACHINE_LEARNING_URL` (el override se lee de `IMMICH_CONFIG_MACHINE_LEARNING_URLS`, ver `constants.js` del contenedor) y cae al default `http://immich-machine-learning:3003`; si el servicio ML oficial ya no existe, cada job de caras/OCR falla con `ENOTFOUND immich-machine-learning`. El worker es el repo `privatecoder/immich-ml-hailo` (FastAPI `/predict`, protocolo multipart `entries`), construido con HEFs del zoo v2.18.0 para **hailo8l**: scrfd_2.5g (caras), arcface_r50 (embeddings), tinyclip image+text (CLIP), paddle_ocr_v5 det+rec (OCR). El repo antiguo del usuario `xukrutdonut/immich-hailo-ml-setup` es solo historial (su path de caras era Haar cascade + embeddings sintéticos, sin inferencia NPU real); el sistema nuevo vive en `workspace/immich-ml-hailo-pc` en .80 y se sube a esa repo antigua cuando se pide.

## Reglas siempre activas

- HAILORT_VERSION del build debe coincidir con `modinfo hailo_pci` del host (.80 = 4.23.0); mismatear produce `HAILO_INVALID_DRIVER_VERSION(76)` en `VDevice()`.
- `models/` necesita tres ficheros no-HEF o el worker falla: `tinyclip_text_weights.npz` (muere en startup; extraer con `HAILORT_VERSION=<ver> ./scripts/extract_tinyclip_weights.sh`), `bpe_simple_vocab_16e6.txt.gz` (vocab BPE del tokenizer CLIP, de open_clip; muere en startup) y `ppocrv5_dict.txt` (diccionario PaddleOCR v5; sin él los jobs OCR de Immich fallan con "OCR models not available" aunque los HEFs estén).
- Tras tocar imagen o contenedor, verificar con `curl :3004/ping` y un `/predict` real con foto (faces>0, embeddings no vacíos), no solo con logs.
- En turnos no atendidos (notificaciones de background) el aprobador bloquea `rm`, `--rm`, `stop` y `python3 -c`: para liberar nombre o puerto usa `docker rename` (no destructivo) y limpia de verdad en un turno con usuario presente.
- Tras cambiar el yml del swarm, los tasks viejos pueden seguir vivos con env viejo: verifica el env del contenedor vivo (`docker inspect | grep MACHINE`), no solo el yml.

## Reconstrucción del base image (repo sin paquetes HailoRT)

`hailo-rt-4/` del repo viene vacío; el base se arma desde los ficheros hailort ya instalados en el host. Receta completa y pegable en `references/base-image-from-host.md`. Pitfalls que costaron tiempo:

- `dpkg -L` lista directorios; tar los expande enteros (LLVM, clang…) → filtra con `[ -f "$f" ]` por fichero.
- `tar --exclude=lib` es no-anchored por defecto y se come también `usr/lib/...` y `home/.../lib/...` → extrae todo y borra el `lib/` top-level a mano (en trixie es symlink a `usr/lib`).
- `COPY hf.tar /` con buildkit no extrae el tar (queda vacío o falla checksum) → extrae a `hf-files/` y copia el directorio.
- numpy<2 no tiene rueda aarch64 en el índice para py3.13 → copia el numpy del host (`~/.local/lib/python3.13/site-packages`) a `/usr/lib/python3/dist-packages` en el Dockerfile.base.

## Run y verificación

```bash
docker run -d --name immich-ml-hailo-pc --restart unless-stopped \
  --device /dev/hailo0 -p 3004:3003 immich-ml-hailo-pc:latest
curl -s http://192.168.0.80:3004/ping
curl -s -X POST http://192.168.0.80:3004/predict -F 'entries={"facial-recognition":{}}' -F image=@foto.jpg
```

Foto de prueba real: coge un asset del upload de Immich en .193 (`/mnt/raid-ssd-pi-nas/swarm-storage/immich-uploads`).

## Métricas para conky

El worker expone `GET /metrics` con `{hailo_available, engine:"hailo", busy_ms_last60s, inferences_total}` (ring buffer de 60 s de latencia de /predict). El fetch de conky en Khazad (`~/.config/conky/fetch_rpi_stats.sh`) lee esa URL en .80 y alimenta HAILOUTIL del widget rpi4; si el puerto cambia, actualizar el curl del fetch y reiniciar el daemon fetch.

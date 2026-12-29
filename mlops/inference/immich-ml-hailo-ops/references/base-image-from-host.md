# Base image HailoRT desde ficheros del host

El repo no commitea los paquetes HailoRT (`hailo-rt-4/` vacío). En .80 (Debian trixie, py3.13, hailort 4.23.0 deb+python3-hailort) se reconstruye `hailo-base:v4.23.0` desde los ficheros instalados:

```bash
cd workspace/immich-ml-hailo-pc
SP=$HOME/.local/lib/python3.13/site-packages
{ dpkg -L hailort | while read f; do [ -f "$f" ] && echo "$f"; done
  echo /usr/lib/python3/dist-packages/hailo_platform
  echo /usr/lib/python3/dist-packages/hailo.cpython-313-aarch64-linux-gnu.so
  echo $SP/numpy; echo $SP/numpy-1.26.4.dist-info
} | tar -cf hf.tar -T -
mkdir hf-files && tar -xf hf.tar -C hf-files && rm -rf hf-files/lib
cat >> Dockerfile.base <<'EOF'
FROM debian:trixie
COPY hf-files/ /
RUN cp -a /home/arkantu/.local/lib/python3.13/site-packages/numpy* /usr/lib/python3/dist-packages/
RUN ldconfig
RUN apt-get update && apt-get install -y --no-install-recommends python3-pip python3-venv && rm -rf /var/lib/apt/lists/*
RUN pip3 install --break-system-packages argcomplete contextlib2 future netaddr
WORKDIR /app
CMD ["bash"]
EOF
docker build --no-cache -f Dockerfile.base -t hailo-base:v4.23.0 .
```

Luego el worker: `docker build -f Dockerfile.immich-ml-hailo --build-arg HAILORT_VERSION=4.23.0 -t immich-ml-hailo-pc .` (COPY ml_target/ y models/; EXPOSE 3003; healthcheck /ping).

Por qué cada paso:
- `[ -f "$f" ]`: dpkg -L incluye directorios; tar los expande enteros y el tar salta a GB.
- `rm -rf hf-files/lib`: el top-level `lib` de trixie es symlink a `usr/lib`; COPY a `/` falla con "cannot copy to non-directory". Los exclude de tar son no-anchored: `--exclude=lib` mata también `usr/lib/...`.
- COPY del directorio, no del tar: buildkit no extrae `COPY hf.tar /`.
- numpy copiado, no pip: el índice aarch64 solo tiene numpy ≥2.1 para py3.13 y el binding quiere <2.

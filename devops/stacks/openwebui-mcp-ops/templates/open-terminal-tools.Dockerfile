# Open Terminal (slim) + pip + toolchain para programacion e IA agentica.
#
# Copiar a <repo>/open-terminal/Dockerfile y en compose cambiar el servicio a:
#   open-terminal:
#     build: { context: ./open-terminal, dockerfile: Dockerfile }
#     image: open-terminal:tools
# El ENTRYPOINT/CMD del base se hereda (tini + entrypoint-slim.sh + "run").
# Ajustar la lista de paquetes al caso; verificar con scripts/open-terminal-smoke-test.sh
# (el build por si solo no prueba que la app siga arrancando con el usuario `user`).
FROM ghcr.io/open-webui/open-terminal:slim

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    NPM_CONFIG_PREFIX=/opt/npm-global \
    PATH=/opt/npm-global/bin:/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin

# ---- toolchain de sistema ---------------------------------------------------
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential cmake ninja-build pkg-config \
        libffi-dev libssl-dev libxml2-dev libxslt1-dev zlib1g-dev libjpeg-dev libpng-dev \
        git git-lfs curl wget ca-certificates gnupg unzip zip xz-utils bzip2 \
        jq ripgrep fd-find bat tree less nano vim-tiny \
        procps psmisc htop tmux \
        openssh-client rsync \
        sqlite3 libsqlite3-dev postgresql-client redis-tools \
        file lsof strace netcat-openbsd dnsutils iputils-ping socat \
        shellcheck fonts-dejavu-core \
        nodejs npm \
    && ldconfig \
    && ln -sf /usr/bin/fdfind /usr/local/bin/fd \
    && ln -sf /usr/bin/batcat /usr/local/bin/bat \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

# gh: existe en trixie, pero no hacer fallar el build por el
RUN (apt-get update && apt-get install -y --no-install-recommends gh) \
    || echo "gh no disponible en apt — se omite"; \
    apt-get clean && rm -rf /var/lib/apt/lists/*

# ---- pip + paquetes ---------------------------------------------------------
# La clave: congelar las versiones base y pasarlas como constraints; si no,
# pip sube fastapi/starlette/pydantic y open-terminal deja de arrancar.
COPY requirements.txt /opt/requirements.txt
RUN python3 -m ensurepip --upgrade \
    && python3 -m pip install --no-cache-dir --upgrade pip setuptools wheel \
    && python3 -m pip freeze --exclude pip --exclude setuptools --exclude wheel \
         > /opt/base-constraints.txt \
    && python3 -m pip install --no-cache-dir \
         -c /opt/base-constraints.txt -r /opt/requirements.txt \
    && python3 -m pip check

# ---- CLIs de Node -----------------------------------------------------------
RUN mkdir -p /opt/npm-global \
    && npm install -g --no-fund --no-audit \
         typescript tsx prettier pnpm \
         @anthropic-ai/claude-code @openai/codex \
    && npm cache clean --force || true

# uid 1000 debe poder instalar sin root. site-packages se queda root-owned a
# proposito: pip en runtime cae a ~/.local (volumen open-terminal-data).
RUN chown -R user:user /opt/npm-global \
    && mkdir -p /home/user/.local/bin && chown -R user:user /home/user

USER root

# Minimal llama.cpp Vulkan node image for arm64 + discrete AMD GPU.
# Copy this file into a build dir, put the STATIC llama-server binary beside it
# (build: -DBUILD_SHARED_LIBS=OFF -DLLAMA_OPENSSL=OFF -DLLAMA_CURL=OFF -DGGML_VULKAN=ON),
# then: docker build -t <node>:vulkan-arm64 .
# Result: ~530 MB, no host libraries mounted at runtime.
FROM debian:trixie-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
      mesa-vulkan-drivers libvulkan1 libgomp1 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY llama-server /opt/llama-server
RUN chmod +x /opt/llama-server

WORKDIR /models
# 1002:67df is the RX 480; set your own PCI id or drop the variable.
ENV MESA_VK_DEVICE_SELECT=1002:67df! \
    GGML_VK_VISIBLE_DEVICES=0

EXPOSE 1234

ENTRYPOINT ["/opt/llama-server"]
# These defaults are ALL replaced by docker run args: repeat them in the run command.
CMD ["--host", "0.0.0.0", "--port", "1234", "-ngl", "99", "-fa", "on", "--jinja", "-c", "8192", "-t", "4", "--metrics"]

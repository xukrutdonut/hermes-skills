---
name: inference-lab
description: Gateway de las skills de inference/serving del homelab (V100, RX480, NPU, Immich ML). Usa cuando una tarea de servir, tunear o debuggear un modelo local no encaje en llama-cpp o serving-llms-vllm.
---

# Inference Lab — gateway

Índice de skills de inference en `mlops/inference/`. Carga con `skill_view(name)` solo la que corresponda.

| Skill | Cuándo |
|---|---|
| llama-cpp | inferencia GGUF local con llama.cpp + descubrimiento de modelos en HF Hub |
| serving-llms-vllm | vLLM: serving de alto throughput, OpenAI API, cuantización |
| ninfer-inference-ops | construir y correr artefactos NInfer (.ninfer) en la V100 |
| lm-studio-ops | administrar LM Studio o un nodo GPU arm64 |
| immich-ml-hailo-ops | operador ML de Immich en Hailo-8L (.80) |
| lapilli-v100-ops | desplegar y servir Lapilli (puerto Basalt) en la V100 |
| nvdriver-v100-ops | depurar o revertir nvdriver en la V100 |
| openvino-genai | servir LLMs en GPUs Intel vía OpenVINO GenAI |
| rustingstrata-v100-ops | desplegar y servir RustingStrata en la V100 |
| local-llm-vram-budgeting | encajar contexto y KV cache de un GGUF local en VRAM |
| huggingface-hub | CLI hf: buscar/descargar/subir modelos y datasets |
| homelab-inference-mesh | operador del stack de inferencia del homelab |

Complementarias ya existentes: `rx480-polaris-ops`.
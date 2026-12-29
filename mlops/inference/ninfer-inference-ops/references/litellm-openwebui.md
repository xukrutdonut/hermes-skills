# Expose ninfer-serve to Open WebUI (via the LiteLLM mesh)

NInfer is NOT an LM Studio runtime and `.ninfer` is not convertible to GGUF - do not try to plug
it into LM Studio. To make it selectable in Open WebUI, publish it through the LiteLLM mesh
(:4000) that Open WebUI already fronts:

1. Pick a free host port before assigning one: `ss -ltn | grep ':<PORT> '` - the 809x range on
   this host is crowded (searxng etc.); verified free: 8090, 8091, 8100.
2. Add a `model_list` entry in `~/produccion/ia-services-stack/litellm/config.yaml`
   (`model: openai/<artifact-model-name>`, `api_base: http://host.docker.internal:<PORT>/v1`,
   `api_key: "sk-mesh"`, max_parallel_requests/rpm/timeout mirroring the other V100 entries),
   then `docker restart litellm` and confirm the name in `curl localhost:4000/v1/models` with the
   master key from `docker exec litellm printenv LITELLM_MASTER_KEY`.
3. Run `ninfer-serve --port <PORT>` inside the container; expose it by running the committed
   image with `-p <PORT>:<PORT>`. Open WebUI then lists the model with no change on its side -
   it pulls its model list from the mesh.

## Etapa de malla (historico)

Cuando la malla estaba viva (2026-11-09) ninfer era el **unico ingress**: cada alias de
`litellm/config.yaml` (`ninfer`, `chat`, `deep`, `fast`, `lms27`, `worker-big`) apuntaba al mismo
engine `openai/qwen3.6-35b-a3b` @ `host.docker.internal:8090/v1`, con `model_info`
`context_length 262144 / max_input_tokens 253952 / max_output_tokens 8192` y
`max_parallel_requests: 2`. Tras tocar `model_info` hay que reiniciar litellm: Open WebUI lee de ahi
el contexto que muestra y contra el que compacta.

- Router: `allowed_fails: 5`, `cooldown_time: 30` para el carril principal. Con `1/60` un solo 400
  (prompt sobredimensionado) sacaba a ninfer de rotacion y **todos** los alias respondian 429.
- `fallbacks: ninfer/chat/deep/lms27 -> [arc]`, `fast/worker-big -> [worker]`: la V100 no tiene
  segundo engine, asi que el fallback real es la iGPU.
- Open WebUI muestra exactamente el `/v1/models` de litellm, con el `prefix_id` de la conexion
  (`mesh.ninfer`, no `ninfer`); un "no models" suele significar que LITELLM se cayo
  (`docker ps -a`), no el backend.
- Delegacion de capacidades (OCR/Hailo, embeddings NPU, CLIP, fanout) es otra tool de Open WebUI
  (`mesh_delegate`); ver la skill `homelab-inference-mesh`.

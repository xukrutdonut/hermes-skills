# lm-evaluation-harness contra el router NInfer (bench de calidad)

Baterias estandar (GSM8K, MMLU-Pro, GPQA, MATH) contra cualquier modelo servido por el router
`:8090`, sin descargar pesos: lm-eval habla con el endpoint OpenAI-compat de ninfer.

## Receta que funciona (lm-eval 0.4.13, verificado 2026-11-25)

```bash
export OPENAI_API_KEY=dummy            # OBLIGATORIO: sin ella, el backend aborta
                                        # 'API key not found' (se lee del env, ignora api_key arg)
~/venvs/lm_eval/bin/pip install 'lm-eval[api]' tenacity backoff tiktoken transformers
                                        # backoff NO lo trae el extra [api]: instalarlo explicito
# Tokenizer HF del MISMO arbol del modelo (Qwen para bonsai/orcarouter). El dir existente de la
# fuente safetensors sirve: /mnt/data/modelos/ninfer-src/Qwen3.8-27B
LMEVAL=~/venvs/lm_eval/bin/lm_eval
"$LMEVAL" --model local-chat-completions \
  --model_args base_url=http://127.0.0.1:8090/v1/chat/completions,api_key=dummy,\\n    tokenizer=/mnt/data/modelos/ninfer-src/Qwen3.8-27B,tokenizer_backend=huggingface,\
    max_tokens=400,seed=42 \
  --apply_chat_template \
  --tasks gsm8k --num_fewshot 0 --limit 100 --batch_size 1 --log_samples \
  --output_path /tmp/lmeval_<modelo>_gsm8k
# Metrica en /tmp/.../<id>/results_<ts>.json -> results.gsm8k['exact_match,flexible-extract']
```

## Trabas resueltas (por que la receta es asi, no alternativa)

- **Backend `openai-completions` NO vale**: monta el payload legacy `{"prompt": ...}`, y ninfer
  responde 400 `missing required field: messages`. Usar SIEMPRE `local-chat-completions`
  (LocalChatCompletion), que manda `messages`.
- **`base_url` = URL COMPLETA del endpoint**, `.../v1/chat/completions`: el backend hace
  `requests.post(self.base_url, ...)` a la URL tal cual, no le anade `/chat/completions`. Con
  `base_url=...:8090/v1` falla 404.
- **`tokenizer_backend=huggingface` necesita `transformers`**: base de lm-eval no lo trae en todos
  los installs; `pip install transformers`. Con `tokenizer_backend=none` el backend salta el
  tokenizer pero `local-chat-completions` exige `--apply_chat_template`, que a su vez necesita un
  tokenizer real.
- **`--apply_chat_template` obligatorio** o LocalChatCompletion aborta con
  `expects messages as list[dict]`. Ojo: con el template aplicado y el router aplicando ademas el
  suyo, hay doble template — funcional para exact-match, no limpiar el prompt a mano.
- El tokenizer debe pertenecer al arbol del modelo (Qwen3 para bonsai/orcarouter; Gemma para
  gemma-4-*): pasar el dir HF correcto por `tokenizer=`. Un dir con `tokenizer.json` +
  `tokenizer_config.json` + `vocab/merges` vale (el de la fuente safetensors ya trae los 5).
- Los modelos ninfer corren con `thinking template default`: contestan con `reasoning_content` +
  `content` final. Exact-match sobre el `content` funciona; si una bateria pide extraer de
  `reasoning_content`, adaptar el extractor.

## Escenarios a elegir (V100 lenta)

La V100 decodifica a ~60-100 tok/s reales. GSM8K --limit 100 0-shot tarda ~5-15 min por modelo;
GPQA (448), MMLU-Pro (miles) o MATH (5k) completos son horas cada uno. Para una comparacion util entre
modelos: GSM8K --limit 100 o MMLU-Pro --limit ~200 por modelo; subir el set solo si una cifra lo
justifica. Cargar cada modelo en el router (`ninfer-mgr.sh load <id>`), correr la bateria, y
relanzar el siguiente — el swap entre modelos no necesita reiniciar el motor.

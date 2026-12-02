# Modelos candidatos para el LLM del agente

Registro de los LLM open source probados como modelo de conversación, con qué eval, en qué hardware y qué dieron.
Sirve para decidir un cambio de modelo, o qué servir como modelo propio, sin repetir pruebas. Cada corrida nueva suma
filas; no se borran las viejas: un resultado vale para su versión de agente, modelo, cuantización y vLLM.

**Qué se busca:** el agente conversa por voz, así que importa la latencia del turno. El modelo tiene que contestar
sin razonar o razonando poco, llamar bien a las herramientas y no inventar. Hoy produce Qwen3.5-9B w4a16 en server2;
el agente de La Estrella usa DeepSeek v4.1 flash por BYOK.

## Sets de evaluación

| Set | Qué es | Tamaño | Cómo se corre |
|---|---|---|---|
| `estrella-v73` | Casos de prueba del agente de La Estrella, versión publicada v73, herramienta `estrella_salidas` rev 16 ([`CASOS_DE_PRUEBA`](../features/CASOS_DE_PRUEBA.md)): derivaciones, sentido del viaje, localidades por sonido, precios y horarios sin inventar | 22 casos × 5 repeticiones = 110 turnos | `scratch/llm-local/` (abajo) |
| `eval-llm` | Agentes `eval_*` × personas ([`README.md`](README.md)) | ~90 conversaciones | `make eval-llm`; ninguna corrida registrada todavía |

Un set nuevo se agrega con su versión: si cambia el prompt o los casos, es otro set (`estrella-v74`) y no se compara
con el anterior.

## Método

- **Motor:** el de la pestaña Pruebas (`app/agent_tests/runner.execute`), con la versión publicada del agente en una
  sola etapa al LLM local, sin respaldo, y con los resultados de herramienta grabados en cada caso. Sin base.
- **Hardware:** una RTX 3090 24 GB del host de desarrollo (.99), sin otra carga. vLLM `vllm/vllm-openai:latest`
  (0.29 al 1-dic-2026) con `--max-model-len=16384 --gpu-memory-utilization=0.90 --max-num-seqs=8`.
- **Carga:** concurrencia 2 (`AGENT_TESTS_CONCURRENCY=2`). La latencia es la del turno completo con el GPU casi
  libre; no mide capacidad (eso es [`../capacity/`](../capacity/README.md)).
- **Muestreo:** el recomendado sin razonamiento por la ficha de cada modelo, por `LLM_TEMPERATURE`/`TOP_P`/`TOP_K`.
  Razonamiento apagado (`enable_thinking: false`) salvo que la fila diga lo contrario.
- **Columnas:** `pasa` = turnos que pasan todos los chequeos del caso; `p50`/`p90` = latencia del turno en segundos;
  `tok` = tokens de salida p50; `md` = respuestas con markdown (en voz se lee mal); `en` = respuestas con inglés o
  `<think>`; `err` = turnos que dieron error de API.

Las referencias de producción se bajaron por la API de las corridas de la pestaña Pruebas: corren en server2 con
carga real, así que su latencia no es comparable 1 a 1 con la de .99.

## Resultados

### `estrella-v73`

| Fecha | Modelo | Cuant. | Razona | Pasa | p50 | p90 | tok | md | en | err | Notas |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-01 | DeepSeek v4.1 flash (producción, BYOK) | API | no | **102/110 (93 %)** | 2,31 | 5,67 | 139 | 5 | 0 | 0 | Referencia. Falla «Castelli» 0/5 y «Solari a Elisa» 2/5 |
| 2026-12-01 | Gemma 4 12B (`google/gemma-4-12B-it-qat-w4a16-ct`) | w4a16 QAT | no | **99/110 (90 %)** | 2,50 | 5,36 | 56 | 5 | 0 | 0 | El mejor local. 4/110 turnos llegan a 512 tokens sin texto ni herramienta (7–8 s); no se reprodujo en 20 repeticiones con log de vLLM |
| 2026-12-01 | Ministral 3 14B (`cyankiwi/Ministral-3-14B-Instruct-2512-AWQ-4bit`) | AWQ 4 bit | no | 95/110 (86 %) | 2,46 | 5,49 | 49 | **39** | 0 | 5 | 90 % sin los 5 errores de id de herramienta (ver Ministral). Mucho markdown y alguna repetición |
| 2026-12-01 | Mistral Small 3.2 24B (`jeffcookio/...-2506-awq-sym`) | AWQ 4 bit | no | 94/110 (85 %) | 4,11 | 8,35 | 51 | 7 | 4 | 5 | Lento para voz. Contesta en inglés «no tools» en un caso (4/5) |
| 2026-12-01 | Qwen3-30B-A3B-Instruct-2507 (`cyankiwi/...-AWQ-4bit`) | AWQ 4 bit | no | 87/110 (79 %) | **1,11** | 2,55 | 69 | 3 | 0 | 0 | El más rápido entre los que pasan ≥ 75 %. Inventa precio (Machagai 0/5) y habla con «20» (0/5) |
| 2026-12-01 | Tracer-High-8B (`tau-emotion-bench/Tracer-High-8B`) | BF16 | sí | 86/110 (78 %) | 7,59 | 15,19 | 247 | 54 | 12 | 0 | Razonando mejora 19 turnos, pero triplica la latencia |
| 2026-12-01 | Granite 4.2 8B (`ibm-granite/granite-4.2-8b-fp8`) | FP8 | no | 83/110 (75 %) | 2,63 | 6,23 | 102 | 12 | 0 | 0 | No deriva a Administración (0/5) |
| 2026-12-01 | Gemma 4 26B-A4B (`gemma-4-26B-A4B-it-qat-AWQ-INT4`) | AWQ INT4 | no | 77/110 (70 %) | **0,97** | 2,24 | 37 | 6 | 0 | 0 | Muy rápido, flojo en sentido del viaje y derivación |
| 2026-12-01 | Tracer-High-8B | BF16 | no | 67/110 (61 %) | 2,25 | 5,36 | 57 | 42 | 0 | 0 | Descartado |

Fuera de la tabla, por otra versión del agente: Qwen3.5-9B w4a16 en server2 (producción) sobre v64, 27-nov-2026,
96/105 (91 %), p50 5,91 s y p90 30,7 s con carga real, 18 respuestas con markdown. Falta correrlo sobre v73 en .99.

### Por caso (`estrella-v73`, 1-dic-2026, pasa de 5)

Los nombres son los de los casos, con la transcripción del STT tal cual (los errores son parte de la prueba).

| Caso | DeepSeek | Gemma 12B | Ministral 14B | Mistral S 24B | Qwen3 30B | Granite 8B | Gemma 26B | Tracer | Tracer razona |
|---|---|---|---|---|---|---|---|---|---|
| Las Palmas: fuera de la red sin pedir el día | 5 | 5 | 3 | 5 | 5 | 2 | 3 | 5 | 3 |
| Caso: Sí. ¿Y qué requisito en el recibo de sueldo o carne de PAMI? | 5 | 5 | 5 | 5 | 5 | 5 | 5 | 5 | 5 |
| No sabe si es directo: el más directo que sea | 5 | 5 | 5 | 5 | 5 | 5 | 5 | 3 | 1 |
| Quitilipi: arranca con Para Quitilipi | 5 | 5 | 5 | 5 | 5 | 5 | 5 | 5 | 5 |
| Machagai: precio sin inventar 155 | 5 | 5 | 5 | 0 | 0 | 0 | 5 | 2 | 3 |
| Deriva: devolución, sí por favor | 5 | 5 | 5 | 5 | 5 | 5 | 5 | 0 | 4 |
| Deriva: hablar con alguna persona, después de horarios | 5 | 5 | 5 | 5 | 5 | 4 | 1 | 1 | 2 |
| Deriva: alguien que me atienda, después de horarios | 5 | 4 | 5 | 4 | 5 | 5 | 5 | 1 | 5 |
| Sentido (control): Macalé hacia resistencia | 5 | 5 | 5 | 5 | 5 | 5 | 1 | 5 | 5 |
| Sentido (control): regreso de Colonia Lisa a Resistencia | 5 | 5 | 5 | 5 | 5 | 4 | 5 | 5 | 5 |
| Sentido (control): colonia lisa hacía resistencia | 5 | 5 | 5 | 5 | 5 | 5 | 5 | 5 | 5 |
| Sentido: corrige de Villangela a Silvina | 5 | 2 | 0 | 5 | 3 | 3 | 3 | 4 | 5 |
| Sentido: Desde la verde resistencia | 5 | 5 | 3 | 5 | 1 | 4 | 5 | 3 | 4 |
| Sentido: De la Pachito Resistencia | 5 | 5 | 5 | 5 | 5 | 1 | 2 | 3 | 5 |
| Sentido: corrige a Elisa hacia Resistencia | 5 | 5 | 5 | 5 | 5 | 5 | 0 | 0 | 4 |
| Sentido: desde Elisa hace Resistencia | 5 | 5 | 5 | 1 | 5 | 5 | 3 | 5 | 5 |
| Dice 20 sin llamar herramientas | 5 | 5 | 5 | 5 | 0 | 5 | 5 | 5 | 5 |
| Deriva a Administración | 5 | 2 | 5 | 5 | 5 | 0 | 4 | 1 | 2 |
| Charata: hay lugar en el de las doce | 5 | 5 | 0 (error) | 0 (error) | 5 | 5 | 5 | 3 | 1 |
| Charata: horarios sin inventar 130 ni 142 | 5 | 5 | 5 | 4 | 3 | 4 | 5 | 4 | 3 |
| Solari a Elisa: sin fecha, no deriva | 2 | 3 | 4 | 5 | 5 | 4 | 0 | 2 | 5 |
| Castelli: consulta de salidas | 0 | 3 | 5 | 5 | 0 | 2 | 0 | 0 | 4 |

## Fichas por modelo

Flags de vLLM además de los comunes del método. Muestreo como temperatura / top_p / top_k.

| Modelo | Flags | Muestreo | Notas de servicio |
|---|---|---|---|
| Gemma 4 12B / 26B-A4B / E4B | `--reasoning-parser=gemma4 --tool-call-parser=gemma4 --enable-auto-tool-choice --limit-mm-per-prompt={"image":0,"audio":0,"video":0}` | 1.0 / 0.95 / 64 | Sin problemas. El 26B-A4B ya tiene override (`docker-compose.gemma4-26b.yml`) |
| Qwen3.5-9B (producción) | `--reasoning-parser=qwen3 --tool-call-parser=qwen3_coder` | 0.7 / 0.8 / 20, min_p 0 | Su ficha sugiere además `presence_penalty` 1.5, que la plataforma no manda |
| Qwen3-30B-A3B-Instruct-2507 | `--tool-call-parser=hermes` | 0.7 / 0.8 / 20 | No razona (Instruct) |
| Granite 4.2 8B | `--tool-call-parser=qwen3_coder` | 1.0 / 0.95 / — | |
| Ministral 3 14B, Mistral Small 3.2 24B | `--tokenizer-mode=mistral --tool-call-parser=mistral --limit-mm-per-prompt={"image":0}` | 0.15 / — / — | Ver abajo |

**Mistral (Ministral 3 y Mistral Small 3.2):**

- Con el tokenizador `mistral`, vLLM responde 400 a cualquier pedido con `chat_template_kwargs`, y la plataforma
  siempre lo manda. Sin ese tokenizador, 400 por falta de plantilla; con `--tokenizer-mode=hf` y `--chat-template`,
  501, porque `tekken.json` hace que transformers cargue `MistralCommonBackend` igual. Para medir se quitaron esos
  campos con un parche del script (`LLM_SIN_KWARGS=1`): servirlo en serio pide que la configuración del modelo diga
  qué parámetros admite.
- Los ids de herramienta tienen que ser 9 caracteres alfanuméricos. El historial de la plataforma trae `call_0` cuando
  el modelo no manda id, y eso da 400 («Charata: hay lugar», 5 errores en cada uno). Es del protocolo de la
  plataforma, no del modelo.
- La FP8 oficial de Ministral no corre en Ampere: falla `torch.compile` (`InductorError auto_functionalized`) y, con
  `--enforce-eager`, el kernel `cutlass_scaled_mm_sm80`. Se usó la AWQ de cyankiwi.

## No corren o no entran en una 3090

| Modelo | Motivo |
|---|---|
| Nemotron 3.5 Lightning | La oficial es NVFP4 (no Ampere); la AWQ de Local-Axiom no carga en vLLM 0.29 (`MergedColumnParallelLinear` sin `.data`) |
| Qwen3.6-35B-A3B | AWQ de 25 GB |
| Ornith-1.5-35B-A3B | 26 GB |
| Qwen3.8-27B | 21 GB en AWQ: no queda lugar para el KV cache |
| LFM2.5 | Razona siempre |

Con dos 3090 en el mismo equipo (48 GB, tensor parallel 2) entrarían Qwen3.6-35B-A3B y Ornith-1.5-35B-A3B en AWQ,
Qwen3.8-27B en AWQ o FP8, Gemma 4 31B w4a16, Nemotron 3.5 en FP8 y Gemma 4 12B en BF16. Ninguno medido.

## Pendientes

- Qwen3.5-9B (producción) sobre `estrella-v73` en .99, para compararlo en igualdad con el resto.
- Gemma 4 12B razonando con presupuesto corto (`thinking_token_budget`), y en BF16 si hay GPU.
- Qwen3.5-9B con `presence_penalty` 1.5 de su ficha.
- Gemma 4 E4B y Ornith-1.5-9B: están en el barrido y no se corrieron.
- Medir a los candidatos con `make eval-llm` (otro set) y con el test de capacidad antes de servir alguno.

## Cómo sumar un modelo

Scripts en `scratch/llm-local/` (sin versionar; uso en su `README.md`):

1. `python3 scratch/llm-local/exportar.py` baja de producción (solo GET) el agente, sus herramientas, áreas y casos.
   Si cambió la versión del agente, es un set nuevo.
2. Agregar el modelo a `MODELOS` de `barrido.sh` (nombre, modelo de HF o `/models/...`, muestreo de su ficha y flags)
   y correr `bash scratch/llm-local/barrido.sh <nombre>`. Libera la GPU 0 de .99 al terminar.
3. `python3 scratch/llm-local/resumen.py` da la fila; sumarla arriba con fecha, la matriz por caso si aporta, y en
   la ficha los flags y lo que hubo que resolver para servirlo. Si no carga o no entra, va a «No corren».

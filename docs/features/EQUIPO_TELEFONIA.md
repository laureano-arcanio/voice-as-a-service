# Equipo y telefonía

El equipo del cliente (personas, áreas, horarios) atiende llamadas de dos formas: el agente le **deriva** una
llamada en curso (transferencia atendida) o el número lo **atiende el equipo** sin agente; además, el equipo
**llama** desde el panel o la app `telefono.` con el número de la empresa. Todo queda en Conversaciones, con
transcripción, audio por frase, minutos y eventos. Una derivación también puede avisar por WhatsApp a las personas del
equipo, y por WhatsApp de texto se rota entre ellas con plantillas o textos ([WHATSAPP.md](WHATSAPP.md#derivación-a-personas-del-equipo)).

Estado: en producción (derivación desde el 23-oct-2026; llamadas directas desde el 27-oct-2026; app `telefono.`
desde el 28-oct-2026). La derivación está probada con llamadas reales en producción (30-oct-2026); las llamadas
directas y la entrante al equipo, todavía no. El reparto agente/equipo de la entrante está desplegado en producción
desde el 18-nov-2026 (verificado en dev el 17-nov-2026); todavía no está configurado en ningún número. Plan:
`tiers.max_team_members` (`TIER_HAS["team"]`; Free 0,
Mostrador 1, Sucursal 5, Interno sin tope; cuenta a todas las personas, el dueño incluido) y `tiers.direct_calls`
(`TIER_HAS["direct_calls"]`; todos menos Free; la saliente necesita además `outbound_calls`).

## Modelo de datos

| Tabla / columna | Qué es | Migración |
|---|---|---|
| `team_members` | Persona del cliente: `name`, `phone` (E.164 argentino), `user_id` (usuario del panel, opcional; **único**: una persona por usuario, índice parcial), `active`, `whatsapp_notify` (le llegan por WhatsApp, a su `phone`, los avisos y la rotación), `ip_phone_user` e `ip_phone_md5` (su teléfono IP registrado en nuestro Asterisk; único; [TELEFONOS_IP.md](TELEFONOS_IP.md)). Necesita teléfono, teléfono IP o acceso al panel | 0023, 0042, 0048, 0064, 0074 |
| `users.client_role` | Rol dentro del cliente: `admin` o `user`; nulo cuenta como Usuario. Todo usuario `client` tiene una persona en `team_members` (0064 vincula por nombre o crea la persona) | 0064 |
| `handoff_areas` | Área ("Ventas"): `description`, `active`, `strategy` (`sequential`/`round_robin`, con `last_member_id`), `ring_seconds` (20), `schedule`, `fallback` (`take_message`), `on_person_hangup` (`resume`/`end`), `return_digits` (`2`), `connect_on_answer` (bool, default `false`: los miembros conectan apenas atienden, para una centralita o IVR), `messages` (JSON, pisa los default); a qué área pasa fuera de horario (`after_hours_area_id`) o si nadie acepta (`no_answer_area_id`, del mismo cliente y no ella misma) o a qué persona se llama (`no_answer_member_id`, del cliente, con teléfono o teléfono IP y fuera del área; excluyente con `no_answer_area_id`); `delivery` (`call` o `whatsapp`: solo aviso) y `whatsapp` (`account_id`, `template`, `call_template`, `accept_template`, `wait_seconds`; en una cuenta de Meta cada momento es `{name, language, params}` y en una cuenta QR `{text}`) | 0023, 0048, 0052, 0063 |
| `handoff_area_members` | Personas del área, con `position` | 0023 |
| `events` | Línea de tiempo: `client_id`, `at`, `type`, `actor`, `conversation_id`, `area_id`, `team_member_id`, `data` | 0023 |
| `tiers.max_team_members` | Tope de personas (`NULL` sin tope, `0` no incluido) | 0023 |
| `handoff_legs` | Un tramo por intento a una persona: `area_id` (nulo en las entrantes al equipo), `team_member_id`, `phone`, `result` (también `whatsapp_sent` e `interrupted` en la rotación por WhatsApp), `sip_status`, `created_at`/`answered_at`/`connected_at`/`ended_at`, `billed_seconds`, `wamid` (la plantilla o texto enviado; único), `ip_phone` (el tramo fue a un teléfono IP: no ocupa canal de Anura) | 0024, 0048, 0074 |
| `call_logs.user_id`, `answered_by` (`agent`/`team`), `opted_out_confirmed` | Quién llamó o atendió; quién atendió la entrante; se llamó a una baja con confirmación | 0039 |
| `phone_numbers.answer_mode` (`team`/`agent`), `ring_first` (`phone`/`panel`), `ring_seconds` (5-60, 20), `schedule`, `team_fallback` (`agent`/`member`/`voicemail`/`hangup`), `team_fallback_message` | Quién atiende el número y cómo (default `agent`, 0045) | 0039 |
| `phone_numbers.team_fallback_member_id` (FK `team_members`, SET NULL) | Con `team_fallback=member`, la persona a la que se llama si nadie atiende o fuera de horario: del cliente, con teléfono, activa al elegirla y fuera del número | 0053 |
| `phone_numbers.strategy` (`sequential`/`round_robin`, default `sequential`), `last_member_id` (FK `team_members`, SET NULL) | Orden de los celulares del número, como en las áreas: la última que atendió en su celular | 0050 |
| `phone_numbers.team_connect_on_answer` (bool, default `false`), `team_hold_music` (bool, default `true`) | Con `team`: conectar apenas atiende el teléfono, sin whisper ni tecla ni detección de contestador (para destinos que siempre atienden, como una central); música o silencio mientras suena. Los números existentes siguen con whisper y música | 0051 |
| `phone_numbers.team_retry_seconds` (int, default `0`), `team_retry_interval_seconds` (int, default `30`), `team_retry_message` (texto, default vacío) | Con `team`: etapa de reintentos antes del respaldo. Si nadie atiende, se vuelve a llamar cada `team_retry_interval_seconds` durante `team_retry_seconds` (0, sin reintentos; 15 a 300, de a 15), con aviso y música; vacío, el aviso por defecto. Los números existentes no reintentan | 0054 |
| `phone_numbers.team_busy_message`, `team_no_answer_message` (texto, default vacío) | Con `team`: lo que se dice apenas una persona da ocupado o no atiende, antes de seguir con la siguiente. Vacío usa el aviso por defecto (`app/voice/direct.py`). Se dice una vez por motivo en toda la llamada: los reintentos no lo repiten | 0059 |
| `phone_numbers.record_full_call` (bool, default `false`) | Graba la llamada entera por teléfono, con el equipo o con el agente ([Grabación completa](#grabación-completa)). Asignar o liberar el número la apaga | 0055 |
| `phone_numbers.agent_percent` (0-100, default 0), `split_experiment`, `split_started_at`, `split_max_agent_calls` | [Reparto agente/equipo](#reparto-agenteequipo-ab): con `team`, porcentaje de las entrantes que sortea al agente del número; etiqueta del experimento (la genera pasar de 0 a >0 o "experimento nuevo") y desde cuándo corre; tope de activas del brazo agente (NULL, sin tope). Liberar o reasignar el número limpia los cuatro | 0060 |
| `call_logs.split_arm` (`agent`/`team`), `split_reason` (`random`, `cap`, `agent_unavailable`, `team_unavailable`), `split_percent`, `split_experiment` | El brazo sorteado de cada entrante y su motivo, con el porcentaje y la etiqueta al momento; NULL en las llamadas sin reparto (queda también en las rechazadas, si llegó a sortearse) | 0060 |
| `phone_number_members` | Personas del número, en orden | 0039 |
| `user_presence` | `user_id`, `client_id`, `last_seen`: Disponible en el panel | 0039 |
| `call_rings` | Timbre por usuario y entrante en el panel: `status` `ringing`/`answered`/`declined`/`cancelled` (único por conversación y usuario) | 0039 |
| `tiers.direct_calls`, `clients.direct_recording_notice` | Función del plan; aviso de grabación en las directas (apagado) | 0039 |

- `CallMode.directa` (saliente de una persona) es un valor de `call_logs.mode` (texto, sin cambio de esquema). La
  entrante al equipo sigue siendo `entrante`, con `answered_by=team` y la conversación sin agente.
- En la definición del agente (versionada): `handoff.areas` (`area_id` y `when`, hasta 10, sin repetir) y
  `handoff.hold_music` (`enabled`, `track` = `default` o un `.ogg` de `storage/hold-music/`, `volume` 0,05-1,
  default 0,3). `external.on_errors` puede ser `transfer:<area_id>` de una de esas áreas. `workflows` (herramientas
  automáticas antes y después de la conversación) está en [HERRAMIENTAS.md](HERRAMIENTAS.md).
- En los mensajes de la conversación: `Message.at` (hora), `handoff_leg` (tramo) y `person` (nombre de la persona;
  el panel muestra "Ana (equipo)").
- Horario (`schedule`, el mismo en áreas y números): `{tz, week: {mon: [["09:00","18:00"]], ...}, closed:
  ["AAAA-MM-DD"]}`; `null` = siempre. Validado en `services/handoff.validate_schedule`.

## API

Todo bajo `/api/v1`. La UI usa la misma API; el MCP tiene una herramienta por fila (`app/mcp/catalog.py`).

| Ruta | Qué hace | MCP |
|---|---|---|
| `GET/POST /team`, `PATCH/DELETE /team/{id}` | Personas del equipo, con `whatsapp_notify` e `ip_phone` (`{user, status}` o `null`; [TELEFONOS_IP.md](TELEFONOS_IP.md)). `POST` con `email` (y `role`, default `user`) crea la persona y su usuario y manda la invitación: responde `invite`; con `ip_phone: true` le crea la cuenta de teléfono IP. `PATCH` con `email` da acceso a una persona sin usuario; `panel_access: false/true` desactiva/reactiva (sube `session_version`); `role` cambia el rol; `email` de una persona con usuario: 422 `email_readonly` (lo cambia en Perfil con un código). `DELETE` de una persona con usuario borra también su acceso. Solo desde el panel (sesión): email, rol, acceso, invitación y borrar con usuario | `list_team`, `create_team_member`, `update_team_member`, `delete_team_member` (escritura solo Admin) |
| `POST/DELETE /team/{id}/ip-phone` | Crea o regenera el teléfono IP y devuelve los datos **una sola vez** (`{host, port, transport: "tls", srtp, user, password, codec: "PCMA"}`), o lo quita (422 `no_destination` si la persona no tiene otro destino, `no_ip_phone` si no tenía). Solo con la sesión del panel | — |
| `GET/POST /handoff-areas`, `GET/PATCH/DELETE /handoff-areas/{id}` | Áreas con miembros, horario, mensajes, rutas y `whatsapp`. Cada momento de `whatsapp` es una plantilla de Meta (`name`, `language`, `params`) con una cuenta Cloud o un texto (`text`, 1 a 1000 caracteres, con las variables de los mensajes del área) con una cuenta QR; la forma que no corresponde a la cuenta da 422 con `errors[{path: "whatsapp.<clave>", message}]`, como un parámetro inválido o una plantilla que no está aprobada. `used_by` (solo lectura, también en `POST`/`PATCH`): `agents` `[{id, name, when}]` (los del cliente, sin archivar, con el área en `handoff.areas`; `when` vacío = usa la descripción), `phone_numbers` `[{id, e164, label, answer_mode}]` (los de esos agentes) y `whatsapp_accounts` `[{id, display_phone_number}]` (las de esos agentes, solo si el área tiene `template`; las `wa_routes` no cuentan). Es la misma regla que bloquea el borrado. Borrar un área que usa un agente o a la que pasa otra: 409 `area_in_use`. `after_hours_area_id`, `no_answer_area_id`, `no_answer_member_id` y `whatsapp` en `null` quitan la ruta, la persona o las plantillas. «Si nadie atiende» es un área o una persona: los dos juntos, una persona de otro cliente o sin teléfono ni teléfono IP, o que además esté en `member_ids`, dan 422 con `errors[{path: "no_answer_member_id", message}]`; borrar a la persona la limpia. Un mensaje con una variable no admitida o largo da 422 con `detail` (la clave) y `errors[{path: "messages.<clave>", message}]` | `*_handoff_area`, `list_handoff_areas` |
| `GET /handoff-areas/defaults` | Mensajes por defecto, sus variables, qué mensajes salen antes de aceptar (`pre_accept_messages`) con las únicas variables que admiten (`pre_accept_variables`: `area`, `persona`, `horario`) y los textos sugeridos para las cuentas QR (`team_texts`: `aviso`, `rotacion`, `llamada`, `aceptar`) | `get_handoff_area_defaults` |
| `GET /hold-music` | Temas de espera (`default` y los `.ogg`) | `list_hold_music` |
| `GET /events` | Eventos por `conversation_id`, `type` (exacto o prefijo `handoff.`), `since`/`until`, cursor `after_id` | `list_events` |
| `POST /direct-calls` | Saliente directa `{contact_id \| phone, from_number_id?, confirm_opted_out?, user_id?}` → `{conversation_id, room, status, livekit_url, token?, join_url?}` | `start_direct_call` (destructiva) |
| `POST /direct-calls/{id}/join` | Token nuevo para volver a entrar (mismo usuario, llamada activa) | — |
| `POST /direct-calls/{id}/answer`, `/decline` | Atender o rechazar una entrante en el panel | — |
| `PUT /me/presence` `{available}`, `GET /me/ringing` | Pulso de Disponible; entrantes que le suenan | — |
| `GET /team/presence` | Quién está Disponible u ocupado | `list_team_presence` |
| `GET/PUT /clients/{id}/direct-call-settings` `{recording_notice}` | Aviso de grabación en las directas | `get_/update_direct_call_settings` |
| `PATCH /phone-numbers/{id}` | `answer_mode`, `member_ids` (reemplaza, en orden), `strategy`, `ring_first`, `ring_seconds`, `schedule`, `team_fallback`, `team_fallback_member_id`, `team_fallback_message`, `team_connect_on_answer`, `team_hold_music` (los dos, booleanos no nulos; liberar el número los vuelve a `false` y `true`). `team_retry_seconds` (0 a 300, de a 15), `team_retry_interval_seconds` (15 a 120) y `team_retry_message` (hasta 500; se recorta): no nulos, 422 fuera de rango; liberar el número los vuelve a `0`, `30` y vacío. `team_busy_message` y `team_no_answer_message` (hasta 500; se recortan): vacíos usan el aviso por defecto y liberar el número los vacía. `record_full_call` (bool no nulo; aparte del modo, vale con `agent` y con `team`). El reparto agente/equipo: `agent_percent` (0 a 100, solo con `team`; sin agente, 422 `agent_required`; con `answer_mode=agent` se guarda 0), `split_max_agent_calls` (1 a 50 o null, sin tope) y `new_experiment` (bool; la respuesta trae `split_experiment` y `split_started_at`). Otro `team_fallback` sin mandar la persona la limpia; borrar a la persona deja el número en `voicemail`; liberarlo, también | `route_phone_number` |
| `GET /calls` | Filtros `mode`, `user_id`, `answered_by`, `phone`, `contact_id`; `CallOut` con `user_id`, `user_name`, `answered_by`, `opted_out_confirmed`, `contact_id`; el detalle trae `call.team` (`answered`, `person`, `fallback`) | `list_calls`, `get_call` |
| `POST /calls/{id}/hangup` | Cortar (también las directas) | `hangup_call` |
| `GET /reports/transfers` | Panel de derivaciones (Reportes > Transferencias, `advanced_reports`); `/reports/calls` separa agente, directa y equipo, por usuario | `get_report_*` ([REPORTES.md](REPORTES.md)) |

### Roles y acceso al panel

- **Una persona = una fila de `team_members`; su acceso = su usuario `client`.** La persona guarda el teléfono para
  derivar y el nombre; el usuario, el email y la clave. Invariante: todo usuario de cliente tiene exactamente una
  persona (0064).
- **Admin y Usuario.** Admin escribe lo de la cuenta: agentes y herramientas, números y su ruteo, conexiones de LLM,
  secretos y credenciales, WhatsApp, campañas, importar/archivar contactos en lote y bajas, equipo y áreas, plan, cobros
  y API keys. Usuario ve todo, atiende y usa las funciones (reportes, consumo, Estudio, contactos de a uno, llamadas,
  validar agentes y probar herramientas guardadas). La API key de un cliente y el admin de la plataforma (también en
  soporte) cuentan como Admin; el token OAuth de un Usuario no ve ni llama las herramientas `admin_only` del MCP. Las
  API keys y los cobros necesitan usuario (sesión del panel u OAuth), no una API key.
- **Nunca sin Admin:** no se baja de rol, desactiva ni borra al último Admin activo (`services/team_access.py`, con el
  lock del cliente: 409 `last_admin`), desde `/team` ni desde `/users`. Nadie se quita el acceso ni se borra a sí
  mismo; bajarse de rol sí, si queda otro Admin.
- **Altas e invitaciones** mandan mail a cualquier dirección: tope por cliente `TEAM_INVITES_PER_HOUR` (20/hora) → 429
  `too_many_invites`. El email es único global: 409 `email_taken`. El tope de personas se cuenta con el lock del
  cliente.
- **Usuario desactivado:** no suena en la entrante al equipo (el timbre y atender exigen usuario activo) ni puede
  entrar (cookie y OAuth se cierran por `session_version`); su persona y su historial quedan. Las API keys son del
  cliente y siguen.

Errores de las directas (`app/services/direct_calls.py`, `limits.py`, `legal_gate.py`, `phone_numbers.py`):

| Código | Cuándo |
|---|---|
| 429 `direct_calls_not_in_plan` | El plan no la incluye (llamar, atender, poner un número en `team`) |
| 403 `terms_pending` | El cliente no aceptó condiciones y privacidad `2026-10-28` o posteriores |
| 403 `support_read_only` | Admin en "ver como cliente": no llama, no atiende ni se pone Disponible |
| 403 `panel_user_required` | Atender, rechazar, volver a entrar y presencia con API key o admin sin cliente |
| 422 `user_required` / `invalid_user` | `POST /direct-calls` por API key sin `user_id` o con uno que no es usuario activo del cliente. Por OAuth del MCP llama el usuario que autorizó |
| 409 `opted_out` | Contacto dado de baja sin `confirm_opted_out: true` |
| 403 `blocked_number`; 409 `no_phone_number`; 429 `number_suspended` | Número bloqueado; el cliente sin números; el elegido suspendido por el plan |
| 429 `no_channel` y los de cuota (`outbound_minutes`, ...) | Sin canal de Anura libre o sin minutos |
| 403 `not_your_call`; 409 `call_not_active`, `already_answered`, `not_ringing` | `join` de otro usuario o llamada terminada; `answer` tarde o ya rechazada |
| 422 `members_required`, `agent_required` | Número en `team` sin personas; respaldo `agent` o reparto `agent_percent` sin agente en el número |
| 422 `invalid_fallback_member` | Respaldo `member` sin persona, o persona con otro respaldo; de otro cliente, sin teléfono o que está en `member_ids` (estado final); inactiva, solo al elegirla o cambiarla. Con `errors[{path: "team_fallback_member_id", message}]` |

## Flujo

### Derivación (`transfer_call`)

Código: `app/voice/handoff.py` (`Transfer` es la lógica, `RoomLine` el lado de LiveKit), `app/voice/listen.py`
(captura y STT por frase, común con las directas), `app/services/handoff.py` (áreas, horario, orden, mensajes),
`app/llm/platform_tools.py` (herramienta).

1. Al empezar la llamada, `services/handoff.call_areas` deja las áreas del agente en `Progress.handoff_areas`. El
   modelo ve `transfer_call` con `area` como `enum` de los nombres; la descripción lleva cada área con su `when`,
   su horario y si atiende ahora. Vale para todos los agentes, también con `external`. La respuesta que derivó
   guarda el área (`Message.handoff`) y el historial del LLM la reconstruye como `tool_calls` + resultado `tool`
   (`prompt.classic_history`; con Anthropic queda solo el texto); los avisos que siguen van en otro mensaje. Sin
   eso el modelo veía "te paso con X" sin herramienta y en la segunda derivación no la llamaba.
2. El worker dice lo que el modelo escribió en ese turno (si no dijo nada, el mensaje `transfer`) y revisa el
   área (activa, en horario, con miembros con teléfono o teléfono IP) y la cuota: `quota.handoff_check` (cliente
   activo, minutos del plan) y `quota.channels_full` (canales de Anura). Si no se puede: evento
   `handoff.unavailable` y el mensaje que corresponde.
3. Música de espera solo al cliente (`BackgroundAudioPlayer`, tema y volumen del agente) mientras pide el resumen
   del whisper al LLM del turno: el pedido es `handoff.summary_prompt` de la definición (sugerido: "Resumí la llamada
   para la persona del equipo que la va a atender, en una sola frase de hasta 15 palabras: quién llama (si dijo su
   nombre) y qué necesita."; `""` deja solo el formato) seguido de `Respondé en JSON: {"resumen": "..."}`, sin
   razonamiento; si tarda más de 4 s o falla: "una consulta". Es el mismo pedido por WhatsApp y con tu propio agente.
4. Llama a cada miembro (`services/handoff.candidates`: orden o round robin, en horario) con
   `create_sip_participant`, el timbre del área y el número de la empresa como caller ID (el DID por el que entró
   o salió; en WhatsApp y web, el primero del cliente). Una persona con teléfono IP
   ([TELEFONOS_IP.md](TELEFONOS_IP.md)) suena en su teléfono IP por nuestro Asterisk (`sip_call_to=tel…`, sin pasar
   por Anura y sin ocupar canal): la derivación suena ahí aunque tenga celular, y si Asterisk lo da `offline` se
   saltea. Con los canales de Anura llenos se sacan los celulares y se llama solo a los teléfonos IP del área; si
   no queda ninguno, `no_channel` (pasa a `no_answer_area_id`, como `no_members`). Sin minutos salientes no se
   llama, tampoco a un teléfono IP. Identidad `persona-<n>`; los permisos de pistas se fijan
   antes de marcar, así el cliente no oye el timbre ni el whisper.
5. Al atender, en paralelo: STT de los primeros 3 s contra las frases de buzón (`app/campaigns/voicemail.py`) y el
   whisper solo a la persona. Después, `HANDOFF_CONFIRM_SECONDS` (8) para marcar 1. Buzón: `machine`; otra tecla,
   cortar o no marcar: `not_confirmed`; siguiente miembro. Apenas el intento falla (ocupado, sin atender, buzón o
   sin el 1), se avisa al cliente con `messages.busy` o `messages.no_answer` (una vez por área y motivo en la
   derivación), antes de seguir con el siguiente; el mensaje queda en la conversación.
6. Con el 1: conecta las dos pistas y el worker queda en **modo escucha** (sin LLM ni TTS): VAD + STT de cada lado
   en la conversación (`handoff_leg`, `person`) y un WAV por frase si el agente tiene `record_audio`. El LLM ve ese
   tramo como mensajes con su rol y nombre.
7. Termina con: el código de vuelta del área (`return_digits`, `2`) → el agente vuelve con `resume`; la persona
   corta → `resume` o `goodbye` y corta, según `on_person_hangup`; el cliente corta → se borra la room; sin
   minutos del plan.
8. Si nadie de los miembros acepta y el área tiene persona de «Si nadie atiende» (`no_answer_member_id`), se la llama
   una vez como un miembro más (timbre, whisper y el 1 del área; `handoff.dialing` con `no_answer: true`), en lugar
   de pasar a otra área. Un área sin miembros llamables pero con esa persona la llama. Si es de otro cliente, está
   inactiva, sin teléfono o es miembro del área, no se la llama. No entra en el round robin (`last_member_id`).
   Si no acepta o no hay persona: `busy` si el último intento dio ocupado, si no `no_answer`. El texto queda en la conversación
   y el modelo toma el mensaje en el turno siguiente (regla de la plantilla, no del código). Ese aviso ya se dijo
   apenas falló el último intento (regla anterior), así que al volver el agente no se repite: solo se le devuelve la
   palabra.
   Ese aviso de vuelta se puede interrumpir: sin eso LiveKit descarta lo que la persona dice encima
   (`discard_audio_if_uninterruptible`) y un pedido hecho durante el aviso se perdía. "Te paso con…" no se interrumpe.
   Si el modelo derivó sin decir nada, el aviso de transferencia queda como el texto de ese turno.

**Conectar al atender** (`handoff_areas.connect_on_answer`, apagado por defecto; el switch está en el panel y la
ayuda explica lo mismo): para un área que es una centralita o un IVR. A sus miembros no se les pide el 1: se conecta
con la señal SIP de atendido (`handoff.confirmed` con `auto: true`), sin whisper, sin espera del 1 y sin detección de
contestador. El pasajero escucha el mensaje de la central y marca el interno con el teclado: **LiveKit pasa los
dígitos de un participante SIP al otro y el worker no los reenvía** (si lo hiciera, cada dígito llegaría dos veces);
quedan en la conversación como "Marcó …" con el tramo. La primera persona que atiende queda conectada, aunque sea el
buzón de un celular: va en un área de una sola persona. La persona de «Si nadie atiende» es una persona y mantiene el
whisper y el 1. La tecla de vuelta (`return_digits`, `2`) se mira en las teclas de la central, así que un interno que
la marque devuelve el pasajero a la IA: con esta opción conviene un código que no sea un dígito del interno (`#9`).
El `*` del pasajero también llega a Anura (Reglas y trampas). Los minutos del tramo corren desde que el teléfono
atiende, así que la espera en la cola del IVR de la central consume salientes del plan (en La Estrella, ~24 s de
cola: ~0,4 min por llamada). El complemento por WhatsApp (`call_template`) le llega a todo miembro con «Recibe
WhatsApp»: a la central se le apaga ese switch, y la de al aceptar sigue la misma regla. Medido en `make e2e-sip`: un
destino que manda 183 con su IVR y no
contesta (early media) lo da por atendido livekit-sip, así que el pasajero se conecta con ese IVR; una central que
solo hace sonar sin audio (180) no atiende y sigue a la persona de «Si nadie atiende» o a `no_answer_area_id`.

No derivan: loadtest, campañas (metadata `handoff` en `services/calls.py`), la respuesta por WhatsApp a una campaña,
agentes sin áreas (por WhatsApp de texto, sin áreas con plantilla o texto de rotación) y la demo de la landing salvo con `DEMO_HANDOFF=true`.
El WhatsApp de texto deriva por su cuenta ([WHATSAPP.md](WHATSAPP.md#derivación-a-personas-del-equipo)).

**Progreso en pantalla** (tema de datos `handoff_status`). El worker publica un snapshot JSON completo solo al cliente
(`destination_identities`) en cada cambio: uno perdido lo corrige el siguiente. Solo si la metadata trae
`handoff_progress` (`services/calls.prepare_call`): `"names"` en la prueba del panel, `"anonymous"` en el link
para llamar (sin nombres); nunca por teléfono, celular, campañas, loadtest ni en la demo de la landing (también es
`prueba`, por eso lo decide `prepare_call` y no el modo). La entrante al equipo (`run_team`) no publica.

```
{v: 1, id, state: running|connected|failed|notified, result, area, elapsed, phase, phase_elapsed,
 pre: [[fase, s]], reroutes: [{at, from, to, reason}],
 legs: [{n, of, area, person, no_answer, result, phases: [[fase, s]], total}], total}
```

- `id`: número de derivación en la llamada (otra derivación empieza de cero). Segundos con un decimal, medidos con
  el reloj del worker (`monotonic`): `elapsed` y `phase_elapsed` son al enviar y el navegador les suma su reloj
  desde que recibe. `total` es `null` mientras `running`.
- Fases: `preparing` (desde que se crea el `Transfer`: área, horario, cuota), `announcing` ("Te paso con…", solo si
  el modelo no habló), `notifying` (esperando el WhatsApp de un área de aviso) en `pre`; por intento, `dialing`,
  `ringing` (desde que la persona entra a la room, que es cuando suena; sin esa entrada, todo es `dialing`),
  `summary` (esperando el resumen), `whisper` y `waiting_digit`. `pre` y `phases` llevan las cerradas; la en curso
  es `phase`, del intento con `result: null` o de `pre` si no hay; entre intentos, `null`.
- `legs`: `n` de `of` es el lugar en su área (`of` cuenta a la persona de «Si nadie atiende», que va última);
  `person` es el nombre o `null` en anónimo; `no_answer` es `true` solo en el intento de esa persona;
  `result` del intento: `confirmed`, `no_answer`, `busy`, `failed`, `machine`, `not_confirmed`.
- Final, una vez: `connected` (`result: confirmed`, al marcar 1), `notified`, o `failed` con el motivo (el del
  último intento, `after_hours`, `no_members`, `outbound_minutes`, ..., `customer_hung_up` o `error`), antes del
  mensaje de vuelta. Nunca lleva teléfonos ni ids.
- Una falla al publicar se loguea y la derivación sigue (`direct.DataSender`, sin esperar).

Mensajes por área (`DEFAULT_MESSAGES` en `app/services/handoff.py`; variables `{{area}}`, `{{persona}}`,
`{{cliente}}`, `{{resumen}}`, `{{horario}}`, `{{nombre}}`, las variables de la conversación por su nombre (también
las ocultas, que no pasan por el LLM) y las del sistema, como `{{call.phone}}`; hasta 500 caracteres). Las de la derivación (`area`, `persona`,
`cliente`, `resumen`, `horario`) no las pisa una variable de la conversación y una que falta queda vacía.
`busy` y `no_answer` se dicen apenas falla cada intento, una vez por área y motivo en la derivación, y no se
repiten al volver el agente:

| Clave | Default |
|---|---|
| `transfer` | "Te paso con {{area}}, un momento por favor." |
| `whisper` | "Derivación de {{area}}: {{resumen}}. Marcá 1 para atender." |
| `no_answer` | "No pude comunicarte con {{area}} en este momento. Si querés, te tomo el mensaje y te contactan más tarde." |
| `busy` | "En este momento {{area}} está ocupado. Podés volver a llamar en 10 minutos, o te tomo los datos y te contacta alguien del equipo." |
| `after_hours` | "{{area}} atiende {{horario}}. Te tomo el mensaje y te contactan." |
| `resume` / `goodbye` | "¿Te puedo ayudar con algo más?" / "Gracias por comunicarte, que tengas un buen día." |
| `notified` | "Ya le avisé a {{area}}. Te van a contactar." (área de aviso) |
| `post_call_failed` | "No se pudo confirmar el registro." (en lugar de la nota del post-call, por texto) |
| `operator_ack` | "Recibido. Estamos confirmando, te paso los datos en un momento." (al operador que tocó, por texto) |
| `operator_contact` | "Contacto: {{nombre}}, {{cliente}}. Motivo: {{resumen}}. Ya podés responderle desde tu WhatsApp." |
| `accepted` | "{{persona}} recibió tu pedido y te va a contactar. Lo que escribas acá también le llega." (a la persona, por texto) |
| `relay_failed` | "No pude hacerle llegar tu mensaje a {{persona}}. Escribime de nuevo si necesitás avisarle a otra persona." |
| `tap_wait` / `tap_taken` / `tap_closed` | "Estamos confirmando, te paso los datos en un momento." / "Ya la tomó {{persona}}." / "Esta solicitud ya se cerró." (respuestas al toque) |

`operator_ack`, `tap_wait`, `tap_taken` y `tap_closed` salen **antes de que alguien acepte**: un operador que no tomó el
pedido no ve datos de la persona, así que solo admiten `{{area}}`, `{{persona}}` y `{{horario}}`; con otra variable, la
API responde 422 (`errors` con `path` `messages.<clave>`) y la UI marca el campo.

### Rutas, avisos y WhatsApp al equipo

Código: `Transfer` en `app/voice/handoff.py` (voz) y `app/whatsapp/team_notify.py` (envío de plantillas o textos,
común a voz y texto).

- **Rutas:** `Transfer.run` es un bucle sobre las áreas con un conjunto de visitadas. Fuera de horario sigue por
  `after_hours_area_id`; si nadie acepta, no hay personas, no hay canal para los celulares que quedan (y no hay
  teléfonos IP en el área) o faltan minutos del plan, por `no_answer_area_id`, o, si el área tiene persona de «Si
  nadie atiende», se la llama solo cuando nadie acepta o no hay miembros (sin canal o sin minutos no se la llama si
  es un celular; fuera de horario sigue `after_hours_area_id`). La música sigue entre pases y el mensaje (`no_answer`, `after_hours`) sale solo al final. Un ciclo
  se corta al volver a un área ya visitada, y una ruta a un área inactiva o de otro cliente se ignora. Cada pase emite
  `handoff.rerouted`, no `handoff.unavailable`; sin rutas, todo queda como antes. El modelo ve un área cerrada que
  redirige como "atiende ahora". Un rango de horario no cruza la medianoche: para cubrir la noche, el área diurna pasa
  fuera de horario a un área sin horario (`schedule: null`).
- **Área de aviso** (`delivery=whatsapp`, por voz o por texto): no llama ni espera aceptación. Manda una plantilla o
  texto a **una** persona, la primera de las candidatas con «Recibe WhatsApp» (si la rechaza, a la siguiente, salvo
  los fallos de la cuenta), y el agente
  dice `notified` solo si salió; si no, sigue por `no_answer_area_id` o dice `no_answer`. Por voz corre en una tarea
  propia que sobrevive a la derivación: si el cliente corta antes o durante el envío, el aviso sale igual (de mejor
  esfuerzo: `finalize` espera esas tareas hasta 8 s). Antes de enviar se relee a cada persona; quien se fue se saltea, y si
  no se intentó con nadie el resultado es `no_members`, y si la relectura falla, `internal` y no se envía.
- **Complemento de la llamada** (`call_template`, sin botón): a cada persona a la que se llama, una vez por derivación, sin
  demorar el marcado. Va sin botón para que no toquen «Aceptar» en vez de atender.
- **Al aceptar** (`accept_template`, sin botón): a la persona que marca 1 y queda conectada, en una tarea que no demora la
  conexión. Lleva las variables del equipo, ocultas incluidas (los datos de la ficha del pre-call). Sin dedupe: si acepta
  otra derivación de la misma llamada, recibe otra. Sin «Recibe WhatsApp» no sale ni queda falla; si el envío falla,
  `handoff.whatsapp_failed` y la llamada no se entera. Un área de llamada puede tener solo esta plantilla; la entrante al
  equipo no tiene bloque `whatsapp`, así que no sale nunca.
- **Plantillas o textos** (`handoff_areas.whatsapp`): con una cuenta de Meta cada momento es una plantilla (`name`,
  `language`, `params`); `params` es una lista ordenada (Meta recibe por posición): `area`, `persona`, `cliente`,
  `resumen`, `horario`, `nombre` o cualquier nombre `[a-z][a-z0-9_]*` de una variable del pre-call; sin valor va `-`.
  Con una cuenta de WhatsApp por QR (no oficial) cada momento es un texto (`{"text": "..."}`, 1 a 1000 caracteres) con
  las variables de los mensajes del área (`{{area}}`, `{{persona}}`, `{{cliente}}`, `{{resumen}}`, `{{horario}}`,
  `{{nombre}}`, las del pre-call y las del sistema); `cliente` sigue la misma regla de `-` con menos de 8 dígitos.
  El texto sale tal cual, con sus saltos de línea y párrafos: solo se reemplazan las variables (`handoff.render_text`).
  `cliente` (el teléfono de quien llama o escribe; en la prueba del panel, el número simulado, si lo hay) puede ir en
  las cuatro plantillas, también antes de aceptar, para que la persona del equipo pueda devolver el llamado.
  Textos sugeridos en `handoff.TEAM_TEXTS` (`GET /handoff-areas/defaults`, `team_texts`): `aviso` para un área de aviso,
  `rotacion` (con «Respondé este mensaje para tomarlo»), `llamada` al sonar y `aceptar` al aceptar.
  En una cuenta QR la rotación es un texto sin botón: la persona la toma respondiendo un mensaje (el tramo sin contestar
  más reciente que ese número tiene por esa cuenta, con la rotación vigente); un texto que no corresponde a un tramo
  sigue el flujo normal de WhatsApp (`wa_team_reply` si recién recibió un aviso).
  El resumen del LLM (hasta 4 s) solo se pide si una plantilla o un texto lo lleva (`handoff.template_uses`).
  El envío usa la cuenta del área, que tiene que ser del cliente, estar activa y conectada, con plan con WhatsApp (y con
  WhatsApp por QR en una cuenta QR: `whatsapp_qr_not_in_plan`). La forma tiene que corresponder a la cuenta: una QR con
  plantilla queda `_Refused("account_is_qr")` y una Cloud con texto, `template_unsupported`. Tope de 20 s. Si falla,
  queda `handoff.whatsapp_failed` con el motivo y la derivación sigue: nada de esto lanza. Los fallos de la cuenta del
  sidecar (`send_limit`, `not_connected`, `channel_unavailable`) y `template_unsupported` cortan el aviso o la rotación
  sin probar con la siguiente persona; un 400 del sidecar es de la persona y pasa a la siguiente.
  Cada envío (aviso, rotación, complemento, acuse, contacto, respuesta al toque y reenvío) queda en `wa_messages` con
  cliente, área, persona y lo enviado (`detail.template` con sus parámetros, o `detail.body` en un texto por QR); una
  falla previa al envío queda como `not_sent` con su motivo. `handoff.whatsapp_sent` lleva `template` nulo en un texto.
  Se ve en Mensajes ([`WHATSAPP.md`](WHATSAPP.md), "Qué guarda cada envío saliente").
  **Al guardar** (API, UI y MCP), las plantillas nuevas o cambiadas (nombre, idioma, `params` o cuenta) de una cuenta de
  Meta se comprueban contra la lista de Meta de la cuenta: tiene que existir, estar `APPROVED` y llevar un valor por cada
  `{{n}}` del cuerpo; si no, 422 con `errors[].path = whatsapp.<clave>`. Los textos por QR no se comprueban con Meta
  (`changed_templates` los saltea). Las ya guardadas no se vuelven a comprobar (una pausada por Meta no impide editar el
  horario). Si Meta no contesta en 5 s, falla o el token no sirve, se guarda sin comprobar (warning en el log); con la
  lista llena (100, Meta no pagina acá) una plantilla que no aparece no se rechaza; una cuenta de otro cliente no se
  consulta. Límite: `team_notify` manda solo los parámetros del cuerpo, así que una plantilla con variables o imagen en el
  encabezado no se rechaza al guardar y falla al enviarse.
- **Datos del pre-call en la voz:** los mensajes y las plantillas leen `progress.tool_vars` en cada área. Un whisper como
  `Derivación de {{area}}: {{resumen}}. {{nota_operador}}. Marcá 1 para atender.` le dice al operador quién es y si está
  al día; **no oye si se cobró**. Un mensaje `whisper` con `{{cliente}}` da el teléfono antes del 1 (comportamiento previo).
- **Post-call:** al marcar 1 y conectar, la derivación arma el post-call `handoff_accepted` ([HERRAMIENTAS.md](HERRAMIENTAS.md)).
  Un área de aviso no lo arma.
- **Reportes:** el pase a un área de llamada no suma como pedida en esa área; la emergencia cuenta una vez, donde terminó.
  A un área de aviso no es un pase: el pedido quedó sin atender y esa área lo cuenta ([REPORTES.md](REPORTES.md)).
  Con conectar al atender cuenta como conectada aunque haya atendido el IVR (`auto: true`), como en la entrante al equipo.
- **Por texto:** `transfer_call` solo con áreas con `template` (plantilla o texto de rotación); la rotación y el
  reenvío están en [WHATSAPP.md](WHATSAPP.md#derivación-a-personas-del-equipo).
- **Límite aceptado, voz:** un operador desactivado mientras suena la cadena todavía puede ser llamado, oír el whisper con el
  resumen y recibir la plantilla con el resumen y las variables del pre-call. Sale de leer el código; no se reprodujo.

### Saliente directa

Código: `app/services/direct_calls.py`, `app/api/routers/direct_calls.py`, `app/voice/direct.py` (rama al
principio de `entrypoint` en `app/voice/worker.py`), `web/src/features/phone/`.

1. Un usuario aprieta **Llamar** (contacto o número) y elige el número de salida. `POST /direct-calls` valida
   (plan, condiciones, soporte, bloqueado, baja), admite con `quota.admit(..., CallMode.directa)`, crea la
   conversación sin agente y `call_logs.user_id`, despacha el worker y devuelve token de LiveKit. Por API key o
   MCP, en vez de token, `join_url` = `<APP_URL>/telefono/llamada/<id>`: lo abre ese usuario con su sesión
   (click to call desde un CRM o el agente de IA del cliente).
2. El worker espera al usuario en la room (`user-<user_id>`): 30 s desde el panel, 120 s por API/MCP; si no entra,
   `fallida` / `user_not_joined`. Después marca al contacto (`contact`) con un timbre de 40 s y publica el estado
   por datos de la room (tema `call_status`: `joining`, `dialing`, `ringing`, `active`, `ended` con `result`).
3. Al atender: `en_curso`, minutos del plan desde ahí, el aviso de grabación si el cliente lo prendió (WAV
   sintetizado una vez en `storage/notices/<voz>.wav`). Cada frase es un mensaje con su WAV: el contacto como
   `user`, el usuario como `assistant` con `person`; también al panel por el tema `transcript`.
4. Termina cuando corta cualquiera, por la duración máxima o sin minutos del plan. Si el usuario sale (recarga, red), se lo
   espera `PANEL_REJOIN_GRACE_SECONDS` (30) para **Volver a entrar**. Al salir alguien se le pasa silencio al VAD
   y se esperan 3 s el STT de su última frase.

Resultado en `call_logs`: atendida → `finalizada` (`customer_hangup`, `person_hangup`, `max_duration`,
`quota_exhausted` o `hangup_by_user`); cortada antes de que atiendan → `cancelada`; sin atender → `fallida`
(`user_not_joined`, `no_answer`, `busy`, `sip_call_failed` con `sip_status`); el worker sin poder arrancar →
`fallida` / `worker_error`.

### Entrante al equipo

1. `services/calls.start_inbound` ve `answer_mode=team` y arma `InboundCall.team` (`TeamRoute`: personas activas
   con teléfono (celular o teléfono IP) o usuario, en orden o rotadas, `ring_first`, `ring_seconds`, horario,
   respaldo). Sin personas, sin el plan o sin las condiciones aceptadas, la llamada va al agente del número, como
   siempre. Si el que llama es un
   número del mismo cliente (por los últimos 10 dígitos: un fijo llega como `+54` y se guarda `+549`), queda
   `rechazada / team_loop` y el worker corta sin atender: es una central desviada de vuelta a la línea, que si no
   volvería a marcar hasta agotar los canales de toda la plataforma. Nuestro tramo a la central recibe el rechazo y
   pasa al respaldo. Supone que el desvío presenta nuestro número como el que llama (sin comprobar). No aplica a
   WhatsApp ni a `answer_mode=agent`.
2. El worker toma la rama directa (sin LLM): aviso de grabación si está prendido, música (con
   `team_hold_music=false`, silencio: LiveKit ya atendió, así que el que llama no oye ni timbre) y hace sonar según
   `ring_first`:
   - `phone`: a cada persona en su teléfono (celular, o su teléfono IP si tiene:
     [`TELEFONOS_IP.md`](TELEFONOS_IP.md)), en orden (`Transfer.run_team`, sin área ni código de vuelta; tramos en
     `handoff_legs` con `area_id` nulo y eventos `handoff.*`). Whisper: "Llamada a {{linea}} de {{cliente}}. Marcá 1
     para atender." Con `team_connect_on_answer`, sin whisper ni 1: se conecta con la señal SIP de atendido
     (`handoff.confirmed` con `auto: true`). Si nadie atiende, en el panel a los Disponibles.
   - `panel`: a todos los Disponibles a la vez (`call_rings`, atiende el primero); si nadie atiende o no hay nadie,
     a los teléfonos en orden.
   - Una persona sin teléfono suena solo en el panel; una sin usuario, solo en su teléfono.
   - El teléfono IP que Asterisk da `offline` en `phones/status` se saltea al armar cada pasada, sin marcarlo ni
     avisar (un reintento vuelve a leer el estado). Si no queda nadie llamable en la etapa, termina enseguida: sigue
     el panel, los reintentos o el respaldo.
   - El orden de los teléfonos es `strategy`: `sequential`, siempre desde la primera; `round_robin`, desde la
     siguiente a `last_member_id` (`handoff.rotate`, la misma de las áreas; si ya no está en el número, desde la
     primera). El panel suena a todos a la vez, sin orden.
   Apenas una persona da ocupado o no atiende, se corta la música y se avisa a quien llama con
   `team_busy_message`/`team_no_answer_message` (vacío, "La línea está ocupada…" / "Ahora no podemos atenderte…"),
   antes de seguir con la siguiente; después vuelve la música. Se dice una vez por motivo en toda la llamada (los
   reintentos no lo repiten) y solo lo oye quien llama: la persona que falló ya salió y la siguiente todavía no
   fue marcada.
3. Atiende alguien: se apagan los demás timbres, se conectan y se graba y transcribe como la saliente. Si corta
   la persona, termina (no hay agente al que volver). Atendida en su teléfono (celular o teléfono IP), queda el
   `user_id` de la persona si tiene usuario y se anota en `phone_numbers.last_member_id` (con cualquier `strategy`;
   solo si el número sigue siendo del cliente y la persona existe; un error al anotar se loguea y la llamada
   sigue). Atender en el panel no cuenta como la última. La central ve nuestro número de Anura, no el del que llama (Anura exige un número
   propio como caller ID).
   - **Conectar al atender** es para destinos que siempre atienden (una central con IVR, que el detector de
     contestador marcaría `machine`): sin el 1 no hay detección de contestador y el buzón de un celular queda
     conectado con el que llama. La siguiente persona y el respaldo corren solo si el teléfono no atiende, da
     ocupado o falla. Minutos como siempre: el tramo cuenta desde que atiende.
   - Los dígitos que marca el que llama llegan a la persona conectada (LiveKit los pasa entre los participantes
     SIP; medido en `make e2e-sip`): sirve para el IVR de una central, y un `*` también llega (ver Reglas y trampas).
4. **Reintentos** (`team_retry_seconds` > 0; fuera de horario no): si nadie atiende la primera pasada (ocupado, sin
   atender, 503, no marca 1, buzón, nadie Disponible en el panel), se corta la música, se dice el aviso
   (`team_retry_message` o "En este momento no podemos atenderte. Por favor, esperá en línea.", sin abrir las
   pistas: la persona del siguiente intento no lo oye), vuelve la música y evento `team.retry` con `seconds`. Cada
   `team_retry_interval_seconds` de música, otra pasada completa (todas las personas, en el mismo orden), hasta
   `team_retry_seconds` desde el aviso: un intento que empieza antes del tope termina su timbre; después no se empieza
   otro, y si no entra ni uno no hay aviso. También termina la etapa: 150 s antes del tope de duración (deja el buzón
   y los mensajes), sin minutos del plan, si la pasada no pudo llamar por minutos, plan o tope de intentos
   (sin canal libre sí se reintenta), y al llegar a `MAX_ATTEMPTS` (30 tramos por llamada) dejando uno para la
   persona de respaldo. A quien atendió en el panel y no entró no se le vuelve a sonar. Si el que llama corta en la
   espera, `customer_hung_up` sin respaldo. Ej.: timbre 60 s, 3 min cada 30 s, con una persona que no atiende: 3
   reintentos; si da ocupado, uno cada ~30 s.
5. Nadie atiende (`team_no_answer`) o fuera de horario (`after_hours`): evento `team.fallback` (con `retries`, los
   reintentos hechos, si hubo etapa) y el respaldo:
   - `agent`: `direct_calls.fallback_to_agent` pasa la conversación al agente del número (`answered_by=agent`) y el
     worker arranca la sesión en la misma room; con el agente archivado, toma el mensaje.
   - `member`: evento `team.fallback` con `fallback=member` y una vez al teléfono de `team_fallback_member_id`
     (`TeamRoute.fallback_member`, solo si está activa y con teléfono o teléfono IP), como los teléfonos del número:
     whisper y 1, o conectar al atender si está prendido, y música según `team_hold_music` (`Transfer.run_team`, un
     tramo más con `area_id` nulo, cuota y canal como los demás). Si atiende, termina como una atendida en el
     teléfono, sin anotar `last_member_id`; si no, o no se la puede llamar (su teléfono IP está apagado), `voicemail`.
   - `voicemail` (default): mensaje (el del número o "Ahora no podemos atenderte. Dejá tu mensaje y te llamamos.")
     y graba hasta 120 s con transcripción.
   - `hangup`: mensaje y corta.
6. Las llamadas de WhatsApp al mismo DID siguen el mismo ruteo; una regla de `wa_routes` que elige agente manda.
   La entrante usa `VLLM_TTS_VOICE` (no hay voz por cliente).

### Reparto agente/equipo (A/B)

Un número `team` puede mandar un porcentaje configurable de las entrantes al agente del número y el resto al
equipo (`agent_percent`, 0-100; tope opcional `split_max_agent_calls`; se cambia por PATCH, sin deploy). El
sorteo es **independiente por llamada** (Bernoulli: `SystemRandom().random() * 100 < agent_percent`), sin
cuotas diarias ni horarios y sin mirar al que llama: el mismo llamante puede caer en los dos brazos, y con
cualquier volumen converge al porcentaje. No hay modo nuevo: `answer_mode` sigue `team`/`agent`.

Orden en `start_inbound`, solo con `answer_mode=team`, `agent_percent > 0` y **sin regla de WhatsApp** (una
llamada con regla de `wa_routes`, aunque su agente esté archivado, nunca se sortea):

1. Se arma el equipo como siempre; si no es usable (sin personas, plan o condiciones), la llamada va al agente
   como hoy y se registra brazo `agent`, motivo `team_unavailable`.
2. El chequeo de bucle (`team_loop`) corre **antes** del sorteo: la vuelta de la central del cliente no cae en
   el brazo agente (se corta igual que hoy y no entra al experimento).
3. Sorteo. Si sale agente: sin agente o archivado, al equipo con `agent_unavailable`; con el tope de activas
   del brazo agente alcanzado, al equipo con `cap` (la cuenta y la inserción van bajo advisory lock de Postgres
   hasta el commit: dos entrantes a la vez no pasan las dos el tope).
4. Cada llamada queda en `call_logs` con `split_arm` (`agent`/`team`), `split_reason` (`random`, `cap`,
   `agent_unavailable`, `team_unavailable`), `split_percent` y `split_experiment`, también en las rechazadas;
   sin reparto, todo NULL. `answered_by` no se usa para el brazo (el respaldo `fallback_to_agent` lo pisa).

- La etiqueta `split_experiment` la genera pasar de 0 a >0 o `new_experiment: true` (separa el análisis desde
  ahí); cambiar el porcentaje no la cambia (cada llamada lleva el suyo). Liberar o reasignar el número limpia
  los cuatro campos; las `call_logs` ya registradas quedan.
- `agent_percent > 0` sin agente en el número: 422 `agent_required`; quitárselo a un número repartido, igual
  (poner el reparto en 0 en el mismo PATCH si es lo buscado). Con `answer_mode=agent` el porcentaje se guarda 0.
- **Minutos:** cada brazo consume como hoy; el brazo agente que deriva suma su parte a las entrantes, como
  cualquier llamada del agente.
- **Revert:** la migración 0060 solo agrega; el código viejo ignora `agent_percent` y el número vuelve al 100 %
  al equipo. Para pausar sin deploy: PATCH `agent_percent: 0`.
- Latencia medida en dev (Postgres, 50 entrantes): sin reparto 5,2 ms; siempre-agente (sorteo + lock + cuenta
  del tope, el peor caso) 5,8 ms. Sin GPU ni red para decidir.
- **Panel:** en Números, la tercera opción **Agente y equipo** abre el editor con agente, porcentaje y tope; la fila
  muestra "N % al agente". El resultado se lee en Reportes > Reparto ([REPORTES.md](REPORTES.md)), agrupado por
  experimento y porcentaje, con los llamantes que pasaron por los dos brazos.

### Teclas marcadas

Código: `app/voice/dtmf.py` (`Keys` agrupa, `KeyLog` guarda, `AgentKeys` las lleva al agente). Las teclas de quien llama quedan en la conversación
en su lugar, como un mensaje `role=user` con texto `Marcó 123` y `Message.dtmf="123"`; exportes, MCP (`get_call`),
el resumen de la derivación lee el texto sin cambios.

- **Dónde:** entrante al equipo en todas sus fases (música, timbre, hablando en el panel o el celular, buzón:
  `RoomLine.on_dtmf`, solo para la identidad de quien llama), derivación del agente (el worker fija `on_dtmf` al
  crear el `Transfer` y lo limpia al terminar, porque la `RoomLine` sigue registrada) y saliente directa
  (`OutboundRoom`: el contacto como `user`, el usuario del panel como `assistant` con `person`; el teclado del panel
  usa `publishDtmf`, que llega como `sip_dtmf_received`, y también al contacto). Las teclas de la persona del equipo (el 1, la tecla de vuelta) no se guardan.
- **Con el agente** (fuera de una derivación): el grupo es un turno del usuario.
  El worker escucha `sip_dtmf_received` de quien llama desde que arranca la sesión; el grupo se cierra 3 s después
  del último dígito y entra por `session.generate_reply(user_input="Marcó 123")` → `llm_node` → `process_turn(…,
  dtmf="123")`, como una frase dicha: el LLM (o el agente externo) recibe `Marcó 123` como mensaje `user`. No corta lo
  que está diciendo el agente: la respuesta se encola detrás. Mudo durante la derivación (las guarda la línea) y al
  cortar (un grupo abierto se descarta); la entrante al equipo termina antes de que arranque la sesión. Si en el
  mismo turno entra también una frase dicha, va unida ("Quiero la opción Marcó 2") y sin `dtmf`; lo mismo si quien
  llama habla encima de la respuesta a las teclas y el turno se deshace. Sin reglas de prompt: qué hacer con las
  teclas lo dice la definición del agente.
- **Grupo:** los dígitos de la misma parte con menos de 3 s entre uno y otro (`GROUP_PAUSE_SECONDS`) extienden el
  mismo mensaje, que conserva la hora del primero; una frase en el medio o la pausa abren otro. Conectado con una
  persona, el mensaje lleva el `handoff_leg` del tramo (`Transfer.leg`).
- **Evento `call.dtmf`** por dígito (`data.digit`; actor `customer`, o `person` con `data.person` en la saliente).
- **Panel:** cada dígito va por el tema `transcript` con `dtmf` (los dígitos del grupo) y `extend` (reemplaza la
  línea anterior). En Conversaciones, un renglón chico centrado ("Quien llamó marcó 123"), no una burbuja.

### Grabación completa

Opción por número (`record_full_call`, switch **Grabar la llamada completa** en Números): Asterisk graba el audio
entero de la llamada por teléfono (Anura), de quien llama y de quien atiende, como respaldo de los audios por frase
(dialplan, spool y formato: [`TELEFONIA_ANURA.md`](../TELEFONIA_ANURA.md), 1). Afuera: link para llamar, prueba del
panel, demo y WhatsApp. Sin aviso propio: valen `recording_notice` del agente y `direct_recording_notice`.

- **Marcador:** Asterisk graba una entrante si existe `${RECORDINGS_DIR}/line-spool/numbers/<e164>` (en `app`,
  `/app/storage/recordings/line-spool/numbers/`). `app/services/line_spool.py` lo deja como dice la base: existe si el
  número tiene cliente, no está suspendido y tiene `record_full_call`. Se escribe o borra tras el commit de
  `PATCH`, asignar, liberar y borrar el número (si el spool no se puede escribir, lo registra y no falla el pedido) y
  `line_spool_loop` (lifespan de `app`) reconcilia todo al arrancar y cada `LINE_SPOOL_TICK_SECONDS` (60): crea los que
  faltan (spool perdido o restaurado), borra los que no corresponden (suspensión o reasignación del facturador, un
  cambio de `e164`) y solo toca archivos con forma de número (`+` y dígitos).
- **Trampa:** hasta un minuto de desfase si el marcador se pierde o si el facturador suspende el número; apagar o
  prender por la API actúa al instante en la siguiente llamada.
- **Saliente:** `prepare_call` y `prepare_direct_call` ponen `record_full_call` en la metadata si el número de origen
  la tiene; el worker manda `X-Atentina-Rec: <conversation_id>` en `CreateSIPParticipantRequest` (agente, campañas,
  prueba al celular y la pierna del contacto en la directa), nunca en las piernas de personas del equipo.
- **Vínculo:** en la entrante el worker guarda el atributo `atentina.line` en `call_logs.line_id` (`start_inbound`); la
  saliente se reconoce por el nombre (`out-<id sin guiones>.sln`).
- **Conversión** (`app/services/line_recordings.py`, `line_recordings_loop` en el lifespan de `app`, cada
  `LINE_RECORDINGS_TICK_SECONDS`, 10): de a un archivo y en un hilo, toma `done/` (y lo de `rec/` sin escribirse hace
  más de `CALL_MAX_DURATION_SECONDS` + 10 min: Asterisk se cayó a mitad, el audio sirve), busca la llamada, vuelve a
  mirar la opción del número (apagada, número liberado o de otro cliente: borra) y convierte con PyAV a Ogg/Opus
  24 kbps estéreo en `<RECORDINGS_DIR>/<conversation_id>/llamada.ogg` (escribe `.part` y renombra); después borra el
  original. Se borran también los de 0 bytes (no atendió) y los que siguen sin llamada a los 120 s. Medido con
  audio de `make e2e-sip`: 0,18–0,20 MB por minuto; espacio y capacidad en
  [`capacity/ESPACIO_GRABACIONES.md`](../capacity/ESPACIO_GRABACIONES.md).
- **Acceso:** `CallDetail.full_recording` y `GET /calls/{id}/recording` (`audio/ogg`, descarga con
  `llamada-<id>.ogg`), con el mismo chequeo que los audios por frase: otro cliente 404, el admin lo ve. En el detalle
  de la conversación, reproductor y **Descargar** arriba de la transcripción. Se borra con la conversación (mismo
  directorio); se sincroniza sin cifrar a R2 (espejo incremental), como los audios por frase.
- **Trampa:** si se borra la conversación mientras se convierte, el `.ogg` se borra al terminar; el detalle de la
  llamada solo cuenta `*.wav` como audios por frase, por eso el completo no es `.wav`.
- **No comprobado:** Safari con Ogg/Opus (Chrome sí); si no reproduce, el mismo Opus en WebM.

### Presencia y timbre en el panel

- **Disponible:** switch en la barra de llamada. Pulso cada ~20 s (`PUT /me/presence`); sin pulso por
  `PRESENCE_TTL_SECONDS` (60) deja de estarlo. Ocupado = tiene una llamada activa con su `user_id`.
- El panel consulta `GET /me/ringing` cada ~2 s mientras está Disponible. El pulso y el sondeo corren en un Worker
  (`web/src/features/phone/ticker.ts`) porque Chrome frena los timers de una pestaña oculta a uno por minuto.
- `answer` toma el timbre con un `UPDATE` condicional (solo si sigue `ringing`). `answer`, `ring_panel`,
  `cancel_rings` y `release_answer` bloquean primero la fila de la llamada (`FOR UPDATE`) y después `call_rings`:
  mismo orden, sin deadlock. Si atendió y su navegador no entra en `PANEL_JOIN_GRACE_SECONDS` (10), la llamada se
  libera y si entra tarde se lo saca. Un timbre de más de `RING_MAX_SECONDS` (90) no suena ni se atiende.

### UI

- **Tu equipo** (`web/src/features/team/`): personas y áreas con horario, orden, mensajes, tecla de vuelta y qué
  hacer si la persona corta; punto verde de presencia. La persona tiene el interruptor **Recibe WhatsApp** (necesita
  teléfono). El área elige **Cómo se avisa** (**Se llama** o **Solo aviso por WhatsApp**), **Fuera de horario, pasa a**,
  **Si nadie atiende** (el agente toma el mensaje, **Otra área** o **Una persona**: con teléfono, activa y fuera del área; si se
  la suma al área se limpia; en un área de aviso no se ofrece la persona) y su WhatsApp: el número que envía (las cuentas QR van marcadas «· QR») y, en un área de llamada, un switch por momento
  (**Al sonar**, **Al aceptar**, **Rotación por WhatsApp de texto**: la rotación con botón de respuesta rápida, las otras sin
  botón; en una cuenta QR es un texto sin botón que la persona toma respondiendo; apagar uno quita su plantilla, y la
  rotación es lo que habilita al agente de WhatsApp a derivar al área; en una
  llamada no se usa) o, en un área de aviso, la plantilla del aviso (sin botón), el valor de cada `{{n}}` (una variable base o un dato de la herramienta
  de «Antes de la conversación»; si no llega, va «-») y la espera por persona. Con una cuenta QR no se piden plantillas: cada momento es un `Textarea` («Texto del aviso», «Texto al sonar», «Texto al aceptar» o «Texto de rotación») que se llena con `team_texts` al prenderlo, ofrece al tipear `{{` las variables de los mensajes del área y muestra el aviso de riesgo del canal no oficial; la rotación dice que acepta respondiendo el mensaje. Al cambiar de cuenta se limpian las plantillas o textos. En un área de aviso no se validan ni se
  envían como inválidos el timbre, la tecla ni los mensajes ocultos: se conserva lo guardado. La ayuda de los cuatro
  mensajes de antes de aceptar dice qué variables admiten. El área con **Se llama** tiene también **Conectar al
  atender** (apagado por defecto), para una centralita o IVR: el pasajero escucha el mensaje de la central y marca el
  interno, sin aviso a la persona (no le llega el resumen) ni tecla 1, y la primera que atiende queda conectada
  (también un buzón: va en un área de una sola persona); la ayuda dice los minutos de la cola de la central y el
  riesgo del `*`. La fila dice "· conecta al atender", y con la opción prendida y sin persona de «Si nadie atiende» el
  aviso a la persona no se muestra (con persona de respaldo vuelve: lo usa ella); lo guardado se conserva.
  Al editar un área, **Quién deriva acá** (debajo de «Qué atiende») lista los agentes que derivan a ella (link a su pestaña Herramientas, con su «cuándo» o «Usa «Qué atiende»»), sus números (**atiende el equipo** si el número es del equipo) y sus WhatsApp; los links abren en otra pestaña y los de Números y WhatsApp, solo para un Admin. Sin agentes, dice cómo marcarla.
  En Mensajes, **Copiar mensajes de otra área** (áreas del mismo cliente, sin la propia, con mensajes propios) reemplaza
  los del formulario por los de la elegida, con confirmación si ya había textos; no llama a la API, se guarda con el área.
- **Teléfono del equipo** (Canales, `/telefono`, `PlanGate direct_calls`): agenda con búsqueda, "marcá un número",
  bajas con confirmación, bloqueados apagados; `/telefono/llamada/:id` entra a una llamada creada por API o MCP.
- **Barra de llamada** (`CallProvider` en `AppLayout`, hooks `useDirectCall` y `usePresence`): estados, silenciar,
  teclado DTMF (`publishDtmf`), transcripción en vivo, Atender/Rechazar. El panel sale de la room en `pagehide`, no
  con `disconnectOnPageLeave` de LiveKit (cortaba en `beforeunload` cancelado y en `freeze` del celular).
- **Números:** "Atiende: el agente / el equipo" con personas, **En orden** o **Rotativa**, dónde suena primero (**En su teléfono**: sirve un fijo), los switches **Conectar al atender** y **Música mientras suena** (siempre visibles en modo equipo; la fila muestra "· conecta al atender" y "· sin música"), timbre, horario, el switch **Grabar la llamada completa** (con el agente o el equipo; la fila dice "Graba la llamada completa"),
  **Volver a intentar** (0, 1, 2, 3 o 5 min; con valor, **Cada** 15 s, 30 s o 1 min y **Aviso de espera**; la fila agrega
  "· reintenta 3 min cada 30 s"; un valor de la API fuera de las opciones se agrega a la lista) y
  **Si nadie atiende** (`NoAnswerField`, el mismo control del área): pasa al agente, **Llama a una persona** (con teléfono, activa y
  fuera del número), deja un mensaje y graba, o dice el mensaje y corta.
  **Mi cuenta:** "Avisar que la llamada se graba" para las directas. **Tus clientes:** Llamar (directa) junto a
  Llamar con un agente. Ver [GUIA_UI.md](../GUIA_UI.md).

### App `telefono.`

El mismo teléfono (saliente, atender, presencia, timbre, volver a entrar, tonos, subtítulos, guardar contacto) en
una página tipo app de teléfono de Android, para el celular: Favoritos (en el navegador), Recientes
(`GET /calls?user_id=`), Contactos, búsqueda, ficha, teclado (`+` manteniendo el 0, sin `*`) y menú de cuenta. Sin
backend de llamadas propio: usa la API y el `CallProvider` de siempre, con las mismas reglas.

- Código: `web/telefono.html` (entrada aparte del build), `web/src/telefono/`, `web/public/telefono.webmanifest`;
  `app/api/phone_app_host.py`: `GET /movil` en cualquier host y, con el Host de `PHONE_APP_BASE_URL`, `/` es la app
  y solo pasan `/api/v1/` (sin docs), `/assets/` y los íconos; lo demás, 404.
- Sesión: la cookie no lleva `Domain`. `POST /auth/switch {target: phone|panel}` da una URL con un pase de un solo
  uso (60 s, `jti` en memoria del único `app`) en el fragmento `#sesion=`; el destino lo canjea con
  `POST /auth/switch/redeem`. Entrando directo sin sesión, `GET /auth/switch/start` prueba una vez con la del
  panel. Código en `app/services/session_switch.py`, `web/src/features/auth/switch.ts`.
- `telefono` sin tilde: un subdominio con "é" es `xn--...` y complica el certificado.

## Reglas y trampas

- **DTMF `*` en Anura:** marcar `*9` hace que Anura corte la otra llamada activa de la cuenta (~0,3 s, 4 de 4) y a
  veces el `*` no llega. Los códigos para personas van con `#` o un dígito solo (`#9` y `1` probados); nunca `*`.
  Un cliente final que marca `*` + dígito durante una derivación o una entrante al equipo podría cortar el tramo de
  la persona: LiveKit pasa los dígitos de un participante SIP al otro y la plataforma no los puede filtrar.
- **Teclas en claro:** los dígitos se guardan tal cual en la conversación y en `call.dtmf`. Si la llamada pasa por
  un IVR que pide un PIN, un documento o una tarjeta, queda guardado y lo ve quien ve la conversación.
- **Canales de Anura: 10** (`ANURA_CHANNELS`). `quota.busy_channels` cuenta las llamadas activas `entrante`,
  `saliente` y `directa` más los tramos de `handoff_legs` abiertos. Una derivada ocupa 2; una saliente directa, 1;
  una entrante al equipo, 2 si atiende en el celular y 1 en el panel. Con ~5 derivaciones a la vez no quedan
  canales. Sin canal: la derivación no se intenta (`handoff.unavailable`), la saliente da `no_channel` y la
  entrante va al respaldo (o al siguiente reintento). Con reintentos, quien espera ocupa su canal hasta ~4 min (timbre,
  `team_retry_seconds` y mensajes) y cada intento suma otro mientras suena: con la central de un cliente saturada,
  6 entrantes esperando y sus intentos pueden ocupar los 10 canales de toda la plataforma.
- **Minutos:** el tramo del cliente consume los del plan toda la llamada; el de la persona, minutos del plan (en el
  modo separado, salientes) desde que atiende hasta que se cierra, acepte o no, como los cobra Anura
  (`quota.handoff_seconds` suma `handoff_legs`; los en curso, desde `answered_at`). Con la bolsa unificada (default),
  ej.: 3 min con la IA y 5 con la persona = 8 minutos de la misma bolsa; en el modo separado, 8 entrantes y 5
  salientes. Un tramo atendido que no marca 1 (`not_confirmed`) o en el que se detecta un buzón (`machine`)
  descuenta su minuto; sin atender u ocupado, nada. El de la persona de «Si nadie atiende» se cobra igual. Con reintentos, la espera suma
  entrantes, y un celular sin «Conectar al atender» con timbre de más de ~33 s cae en el buzón (`machine`) en cada
  intento: un minuto saliente por intento. Con 0 salientes en el plan no se deriva. `directa` está en `MINUTE_MODES` como `outbound`; en el panel la
  entrante del equipo no gasta salientes ni canal extra.
- **Buzón con Claro (spike con dos celulares):** sin atender, el buzón atiende a los 33,5 s; con un timbre por
  miembro de 20-25 s se corta antes, sin minuto de Anura. Rechazar (doble toque en iPhone) no da ocupado: Claro lo
  manda al buzón, que atiende a los 5,4 s, y el detector por frases lo marcó `machine`. El 486 no se ve nunca con
  Claro. Sin atender, `create_sip_participant` falla con `sip request timed out` (nuestro timeout), no con un código
  de Anura.
- **Tiempos medidos (spike):** timbre hasta atender 6-13,6 s; whisper hasta el 1 6-10,7 s más 3 s de escucha: el
  cliente espera ~18 s desde "te paso". La persona entra a la room al empezar a sonar (8-11 s antes de atender):
  hay que aislarla al publicarse su pista, no al atender (`update_subscriptions` se aplica en 2-3 ms).
- **Corte del cliente con la derivación en curso:** `on_participant_left` borra la room para que la persona no quede
  sola y después llama a `ctx.shutdown`. En livekit-agents 1.8 `ctx.delete_room()` ya devuelve un `Task`: envolverlo en
  `asyncio.create_task` tira `TypeError`, no corre el shutdown y la llamada queda `en_curso`. El cierre que sigue
  tiene su propio tope ([ARQUITECTURA](../ARQUITECTURA.md), "Al cortar").
- **`AudioSource`:** cancelar una tarea en medio de `capture_frame` deja la fuente en `InvalidState` y el audio
  siguiente no sale. La música se corta con una bandera entre frames y `clear_queue()`.
- **Grabación:** la derivación graba el tramo humano solo con `record_audio` del agente (aviso opcional
  `recording_notice`); sin eso, transcribe sin audio. Las directas y las entrantes del equipo graban y transcriben
  **siempre**, sin mirar `record_audio`; el aviso es `clients.direct_recording_notice` (apagado) y avisar y tener el
  consentimiento es del cliente (condiciones `2026-10-28`). ~1,9 MB por minuto de habla en `storage/recordings/`.
- **Gate legal:** `legal_gate.client_accepted_direct_calls` pide, de cada documento, `MIN_DIRECT_CALLS_VERSION`
  (`2026-10-28`) o posterior, aceptada por cualquier usuario del cliente. Una versión nueva no apaga la función. Sin
  aceptar: 403 `terms_pending` y las entrantes de números `team` van al agente. La UI lo muestra con link al modal
  (`/auth/me` trae `legal_pending`).
- **Dos entrantes a la vez** en un número `round_robin` leen el mismo `last_member_id` y arrancan por la misma
  persona, como en las áreas (sin lock en la admisión de la llamada).
- **Números nuevos o liberados arrancan en `agent`** (0045), con `strategy=sequential` y sin `last_member_id`:
  atienden apenas se les elige el agente; el equipo se elige a mano. Un `team` que se queda sin personas manda la
  entrante al agente del número, y sin agente no atiende nadie (`number_without_agent`).
- **Transcripción por frase:** si hablan a la vez, los mensajes quedan ordenados por fin de frase. Sin auriculares
  la voz del contacto puede volver al micrófono. Con la pantalla bloqueada iOS puede cortar el micrófono del panel:
  para recibir, el celular (default) es lo que anda siempre.
- **Contestador de la saliente directa:** los códigos SIP del contacto salen de `campaign_calls.classify_error`,
  sin verificar con Anura.
- **Demo de la landing:** con `DEMO_HANDOFF=true` (prendida), cualquiera de internet hace sonar al equipo de
  `atentina_comercial`, con los topes de la demo (4 llamadas por hora y 10 por día por IP, 120 min diarios) y
  `DEMO_CALL_MAX_SECONDS` (180 s) incluyendo la charla con la persona.
- Un área que usa un agente no se borra (409). Si se borra un `.ogg` en uso, la llamada usa `default` pero el
  agente no se guarda hasta cambiar el tema.

## Desplegar y probar

- Tests (LLM y teléfono falsos): `tests/test_handoff.py`, `test_handoff_transfer.py`, `test_direct_calls.py`,
  `test_direct_voice.py`, `test_split_routing.py` (reparto: sorteo, tope, bucle, regla de WhatsApp y
  validaciones), `test_phone_app_host.py`, `test_whatsapp_team_notify.py`, `test_whatsapp_handoffs.py`,
  `test_voice_wiring.py`, `test_dtmf.py`, `test_dtmf_agent.py`, `test_line_spool.py`, `test_line_recordings.py` y `test_migration_0023/0024/0039/0053.py`, en `make test`. La 0050 (`strategy` del número), la 0051
  (`team_connect_on_answer`, `team_hold_music`) la 0052 (`no_answer_member_id` del área) la 0054 (reintentos), la 0055 (`record_full_call`), la 0056 (`call_logs.line_id`, con índice), la 0059 (`team_busy_message`, `team_no_answer_message`), la 0060 (reparto: `phone_numbers.agent_percent` y las `split_*`) y la 0063 (`handoff_areas.connect_on_answer`) solo agregan columnas, y `test_migration_0051.py`, `test_migration_0054.py`, `test_migration_0055.py`, `test_migration_0056.py`, `test_migration_0059.py`, `test_migration_0060.py` y `test_migration_0063.py` prueban su ida y vuelta; `make migrate-test` las sube y las baja.
- **`make e2e-sip`**: stack aislado (`docker-compose.e2e-sip.yml`, `tests/e2e_sip/`): LiveKit, `livekit-sip` y
  nuestro Asterisk con la config de producción contra un Anura falso, en una red interna sin puertos del host ni
  llamadas reales. Señalización (atiende y marca 1 y 2, ocupado 486, no atiende, buzón, congestión 503, atiende y
  corta, dos tramos aislados), `recording.py` (grabación completa de Asterisk: entrante con y sin marcador, saliente con
  `X-Atentina-Rec` válido e inválido, los dos canales y el DTMF a través del canal grabado; [`TELEFONIA_ANURA.md`](../TELEFONIA_ANURA.md), 1), `transfer.py` (`Transfer` y `RoomLine` reales, también la cadena de áreas por `no_answer_area_id`: música continua, sin mensaje intermedio, un solo `rerouted`, corte de ciclos, el whisper con las variables del pre-call y el post-call `handoff_accepted` armado solo si la persona marca 1; el progreso: `ringing` antes de atender; la persona de «Si nadie atiende» después de dos que no atienden: marca 1 y conecta, o corta y vuelve el agente; un área con conectar al atender contra una centralita falsa que atiende, lee 2 dígitos y no los devuelve: conecta sin whisper, el pasajero marca 1 y 2, la central los recibe y la llamada sigue hasta que corta; y un destino con early media, que se conecta) y `direct.py` (saliente contra un eco
  del Anura falso, con las teclas del panel en la conversación; entrante al equipo por celular, conectar al atender: una
  central falsa que lee un dígito y lo devuelve, para ver que llega el 1 del que llama y queda como "Marcó 1" en el tramo; y, con `team_fallback=member`, la del número que no atiende y la
  persona de respaldo que marca 1; con reintentos, un destino ocupado que da 486 en cada intento, el aviso y el
  respaldo «corta»; y la del número cuya persona tiene el teléfono IP falso de T1: suena, atiende y conecta, y con su
  `status` offline se saltea y el respaldo corta; [`telefonos.py`](TELEFONOS_IP.md) prueba el registro y el dialplan). El timbre en el panel está solo en los tests con LiveKit falso.
- Desplegar un cambio: `make migrate-test` si hay migración, `make migrate`, `make calls-active && make up-agent`
  (recrea `app` y `agent`; la imagen de `app` compila `web/`).
- App `telefono.`: `PHONE_APP_BASE_URL=https://telefono.atentina.com.ar` en `.env` (diff enmascarado), ruta
  `telefono.atentina.com.ar` → `http://localhost:8011` en el túnel (la crea el usuario) y recrear `app`. Sin la
  ruta, se prueba en `app.atentina.com.ar/movil`.
- Volver atrás la 0039: tiene `downgrade` (probado en `tests/test_migration_0039.py`): `make migrate-down REV=0038`,
  con la imagen que todavía tiene la 0039 y antes de volver el código.
- Rutas, avisos y rotación por WhatsApp (0048 y 0049, con `downgrade`): vuelta atrás en [WHATSAPP.md](WHATSAPP.md#desplegar-y-probar).
- Grabación completa, en orden: `make migrate` (0055 y 0056, antes del código); `asterisk` (módulos, dialplan y
  volumen del spool: `make calls-active && make up-pbx`, corta todo) y `make livekit-sip` (header `X-Atentina-Line` del
  trunk entrante); `app` y `agent` (`make calls-active && make up-agent`). Sin marcadores ni header no graba nada:
  Asterisk puede ir antes. `app` arranca escribiendo los marcadores de lo que ya esté prendido (nada, al principio).
- La 0052 (`handoff_areas.no_answer_member_id`) y la 0053 (`phone_numbers.team_fallback_member_id`) van con `make migrate`
  antes del código. Volver atrás la persona del número: **primero** `make migrate-down REV=0052`, con la imagen que todavía
  tiene la 0053 (su `downgrade` pasa `team_fallback='member'` a `voicemail`; el código anterior no conoce `member`:
  `PhoneNumberOut` no valida y el worker da `KeyError`), y después revert y deploy. Las dos personas (área y número):
  `make migrate-down REV=0051`, igual, antes de volver el código.

## Pendientes

- **Plantilla al aceptar** (`accept_template`): sin probar con Meta real (los tests usan el Graph falso): que le
  llegue a quien marca 1, con los datos del pre-call, y que el envío no demore la conexión.
- **Conectar al atender con la central real** (La Estrella): que su desvío presente nuestro número (guarda
  `team_loop`), si responde con IVR en early media sin atender (en `make e2e-sip`, livekit-sip lo da por atendido y
  conecta; con la central real, no verificado) y que su IVR reciba los dígitos por Anura (en `make e2e-sip`, el
  pasajero marca y llegan). Con reintentos: qué devuelve saturada (486, 503, timbre sin fin o atiende con su
  mensaje, que con «Conectar al atender» ya es conectada); se ve en los eventos `handoff.*` de las primeras llamadas.
- **Llamada real con dos celulares propios**, revisando cada caso en Conversaciones:
  - saliente directa: atiende, no atiende, ocupado, inválido, corta cada lado, recarga y Volver a entrar, cerrar la
    pestaña, sin minutos, sin canales, baja con y sin confirmar, bloqueado, con y sin aviso;
  - entrante al equipo: celular (marcando 1), no atiende, fuera de horario, los cuatro respaldos, `phone` y `panel`
    primero con el paso al otro, dos usuarios Disponibles (el segundo ve 409), rechazar, nadie Disponible, el
    WhatsApp del mismo DID y un cliente sin las condiciones aceptadas (va al agente);
  - por API y MCP con `join_url` (el usuario y otro, 403); Free (429) y admin en soporte (403);
  - app `telefono.` en el celular: micrófono con la pantalla bloqueada, eco sin auriculares, salir al cambiar de
    app; y un link a la app desde el Teléfono del panel.
- **Sin probar con LiveKit, Chrome y PostgreSQL reales:** dos que atienden a la vez (locks), Volver a entrar (que
  LiveKit saque la conexión vieja), el silencio al VAD al cortar, el pulso con la pestaña oculta más de 5 min. Los
  tests de directas corren en SQLite (`TEST_DB_DSN` solo cambia el fixture `store`).
- **Eval de `transfer_call`:** no hay escenario en `make eval-llm` que mida si el modelo deriva cuando corresponde
  y no cuando no. También `make mcp-eval` con `start_direct_call` contra `start_call`.
- **CAP corto** de directas y derivaciones mezcladas con llamadas del agente hasta los 10 canales (workers en
  escucha y STT por frase).
- **Retención de grabaciones:** las directas graban siempre y sin retención el disco crece con el uso.
- **Códigos SIP de Anura** (no atiende, ocupado, inexistente) sin verificar con llamadas reales; ocupado y buzón
  en otras operadoras (Personal, Movistar) sin medir. Anura no respondió qué códigos `*` interpreta.
- **Canales de WhatsApp:** las llamadas de WhatsApp cuentan como `entrante` en `busy_channels` aunque no usan un
  canal de Anura: se cuentan de más.
- **Columnas sin uso:** `clients.call_emails`, `clients.call_emails_to`, `call_logs.summary_email` y
  `call_logs.summary_email_attempts` quedaron al quitar el resumen por email (0064); se borran cuando ya no haga
  falta volver atrás.

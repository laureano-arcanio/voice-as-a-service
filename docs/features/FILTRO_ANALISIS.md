# Filtrar conversaciones por los datos del análisis

Estado: implementado. En Conversaciones (voz, API y WhatsApp), Mensajes (chats de WhatsApp) y Chat web se elige un agente
y, con él, uno o más datos de su análisis con un operador y un valor. Es el mismo parámetro en `GET /calls`,
`GET /web-chats` y `GET /messages`, y en el MCP (`list_calls`, `admin_list_calls`, `list_web_chats`). Está en todos los
planes: filtra datos que el cliente ya ve. Afuera: Reportes, exportar, OR entre condiciones y buscar en la transcripción o el
resumen.

## Dónde está el dato

`conversations.fields` (JSONB en Postgres, texto JSON en SQLite): una clave por dato del análisis, en `null` hasta que se
extrae, con el valor ya normalizado por tipo (`app/conversation/workflow.py`). Los tres canales leen el mismo lugar. Una
conversación sin análisis (en cola, fallida o nunca corrida) tiene los datos en `null` o ausentes: no entra en `eq`,
`contains` ni rangos, y sí en `empty`.

## Parámetro `field`

`field=<nombre>:<operador>[:<valor>]`, repetible: condiciones en AND, hasta 5 (el mismo dato dos veces arma un rango). El
valor puede llevar `:`; hasta 200 caracteres. Exige `agent_id` (422 `field_filter_needs_agent`; un agente de otro cliente,
404). Un nombre que el agente no tiene, un operador que no es del tipo o un valor inválido: 422 `invalid_field_filter`.

| Tipo | Operadores |
|---|---|
| `string`, `email`, `email_or_phone` | `contains` (sin mayúsculas), `eq` (sin mayúsculas), `present`, `empty` |
| `phone` | `contains` (el valor se reduce a dígitos), `present`, `empty` |
| `integer` | `eq`, `gte`, `lte` (entero >= 0), `present`, `empty` |
| `boolean` | `eq` (`true` o `false`), `present`, `empty` |
| `choice` | `eq` (sin mayúsculas), `present`, `empty` |

`present`: hay un valor y no es vacío; `empty`: lo contrario, incluida la clave ausente. Un valor guardado con otro tipo
(texto en un dato que hoy es entero, por ejemplo) no coincide con `eq`/`gte`/`lte` y no rompe la lista. `%` y `_` del valor
son literales.

## Qué datos se ofrecen

`GET /agents/{agent_id}/analysis-fields` devuelve `[{name, label, type, options, current}]`: la unión de los datos de
**todas las versiones** del agente. Primero los de la versión vigente, en su orden; después los que solo están en versiones
anteriores (`current: false`). Label y tipo, de la versión más nueva que lo declara; las opciones de un `choice`, la unión de
las versiones. Así se pueden filtrar las conversaciones viejas.

## Trampas

- **Renombres:** no hay mapeo entre versiones. Filtrar por el nombre nuevo no trae las conversaciones que guardaron el
  viejo; un re-análisis con la última versión las pasa al nombre nuevo.
- **Mismo dato con otro tipo entre versiones:** manda el tipo de la versión más nueva.
- **Mensajes:** con `agent_id` o `field` la lista trae solo chats; los salientes no tienen agente ni análisis. `agent_id`
  es parámetro nuevo de `GET /messages`.
- **Rendimiento:** sin índice propio. La condición se evalúa sobre las filas que ya acotan el cliente, las fechas y el agente.
- **Código:** `app/services/field_filters.py` (catálogo, validación y SQL por dialecto). El tipo JSON se lee con una función
  SQL propia (`jsonb_typeof` en Postgres, `json_type` en SQLite) y el nombre va siempre como parámetro: el SQL compilado
  se cachea por forma.

## UI

Ver [`GUIA_UI.md`](../GUIA_UI.md): el filtro aparece con un agente elegido y vive en la URL como `f` repetido
(`nombre:operador:valor`).

## Cómo desplegar

Solo `app` y el build de `web`; sin migración ni claves. La landing se reconstruye por `/desarrolladores/docs/api`.

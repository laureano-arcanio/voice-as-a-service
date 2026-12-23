import json
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from openai import AsyncOpenAI, BadRequestError

from app.conversation.models import (
    KNOWLEDGE_GAP_KINDS,
    AgentTurn,
    ConversationState,
    Extraction,
    Generation,
    KnowledgeGapMention,
    ToolSettings,
    Workflow,
)

from . import params as llm_params
from . import platform_tools
from .prompt import (
    analysis_system_prompt,
    build_extraction_prompt,
    build_turn_messages,
    tool_history,
)
from .spec import NONE, TEMPLATE, ModelSpec

if TYPE_CHECKING:
    from app.tools.conversation import TurnTools

TYPE_SCHEMAS = {
    "string": {"type": "string"},
    "integer": {"type": "integer"},
    "boolean": {"type": "boolean"},
    "email": {"type": "string"},
    "email_or_phone": {"type": "string"},
    "phone": {"type": "string"},
}


def field_schema(spec) -> dict:
    base = {"type": "string", "enum": spec.options} if spec.type == "choice" else TYPE_SCHEMAS[spec.type]
    return {"anyOf": [base, {"type": "null"}]}


def extraction_schema(workflow: Workflow) -> dict:
    """{"fields": {campo: valor o null}, "summary": "..."}; summary solo si el agente lo pide; knowledge_gaps
    solo con knowledge.gaps.enabled (sin maxItems: parse_extraction corta a 5)."""
    specs = workflow.analysis_fields
    fields = {"type": "object", "properties": {n: field_schema(spec) for n, spec in specs.items()},
              "required": list(specs), "additionalProperties": False}
    properties, required = {"fields": fields}, ["fields"]
    if workflow.analysis is not None and workflow.analysis.summary:
        properties["summary"] = {"type": "string"}
        required.append("summary")
    if workflow.knowledge is not None and workflow.knowledge.gaps.enabled:
        properties["knowledge_gaps"] = {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "kind": {"type": "string", "enum": list(KNOWLEDGE_GAP_KINDS)},
                    "team_answer": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                },
                "required": ["question", "kind", "team_answer"],
                "additionalProperties": False,
            },
        }
        required.append("knowledge_gaps")
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


MAX_GAP_MENTIONS = 5


def parse_gaps(raw: Any) -> list[KnowledgeGapMention]:
    """Las menciones validas de knowledge_gaps (hasta 5): question a 300 y team_answer a 2.000; un tipo que no
    corresponde se descarta sin fallar el analisis."""
    out: list[KnowledgeGapMention] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        question = item.get("question")
        kind = item.get("kind")
        if not isinstance(question, str) or not question.strip() or kind not in KNOWLEDGE_GAP_KINDS:
            continue
        team = item.get("team_answer")
        team = team.strip() if isinstance(team, str) else None
        out.append(KnowledgeGapMention(question=question.strip()[:300], kind=kind,
                                       team_answer=team[:2000] if team else None))
        if len(out) >= MAX_GAP_MENTIONS:
            break
    return out


def parse_extraction(content: str, **extra) -> Extraction:
    """La salida guiada del analisis como Extraction (fields, summary y knowledge_gaps)."""
    data = json.loads(content)
    data = data if isinstance(data, dict) else {}
    fields = data.get("fields") if isinstance(data.get("fields"), dict) else {}
    summary = data.get("summary") if isinstance(data.get("summary"), str) else None
    return Extraction(fields=fields, summary=(summary or "").strip() or None,
                      knowledge_gaps=parse_gaps(data.get("knowledge_gaps")), raw=content, **extra)


# Van aparte del muestreo: el tope de salida (_limit) y el switch del razonamiento (segun el dialecto).
_NOT_SAMPLING = {"max_tokens", "enable_thinking"}

# Servidores (base_url) que rechazaron stream_options: se les pide sin usage (los tokens quedan en 0).
_NO_STREAM_USAGE: set[str] = set()


def usage_of(usage) -> tuple[int, int]:
    """(entrada, salida) del `usage` de una respuesta; (0, 0) si el proveedor no lo da."""
    if usage is None:
        return 0, 0
    return int(getattr(usage, "prompt_tokens", 0) or 0), int(getattr(usage, "completion_tokens", 0) or 0)


class LLMClient:
    """Cliente de chat completions (API OpenAI) de un modelo (`ModelSpec`, app/llm/spec.py): arma cada pedido con
    lo que acepta su dialecto. La generacion del agente/etapa pisa la del modelo. La salida JSON es siempre
    guiada (json_schema): un servidor que no la soporta no sirve (se rechaza al probar la conexion)."""

    def __init__(self, spec: ModelSpec, *, generation: Generation | None = None, max_tokens: int | None = None):
        self.spec = spec
        self._base_url = spec.server.base_url
        self.client = AsyncOpenAI(base_url=spec.server.base_url, api_key=spec.server.api_key,
                                  timeout=spec.server.timeout, default_headers=spec.server.headers,
                                  max_retries=spec.dialect.retries)
        self.model = spec.model
        self.provider = spec.provider if spec.dialect.provider else None
        self.label = spec.label or spec.model
        self.max_tokens = max_tokens
        # Parametros del agente/etapa (app/llm/params.py); pisan a los del modelo.
        self.generation = generation.params if generation else {}
        self.options = self._options()

    def _options(self, thinking: bool | None = None, budget: int | None = None) -> dict:
        """Los parametros del pedido: generacion del modelo (la de razonamiento si enable_thinking queda prendido)
        -> thinking/budget del pedido -> generacion del agente/etapa. Solo los que acepta el dialecto, cada uno
        donde viaja (Param.wire)."""
        dialect, spec = self.spec.dialect, self.spec
        request = {k: v for k, v in (("enable_thinking", thinking), ("thinking_token_budget", budget))
                   if v is not None}
        on = dialect.reasoning != NONE and bool(
            llm_params.merge(spec.defaults, request, self.generation).get("enable_thinking"))
        merged = llm_params.merge(spec.thinking_defaults if on else spec.defaults, request, self.generation)
        body, extra = {}, {}
        for name, value in merged.items():
            param = llm_params.CATALOG.get(name)
            if param is None or name not in dialect.params or name in _NOT_SAMPLING:
                continue
            (extra if param.wire == "extra_body" else body)[name] = value
        if dialect.reasoning == TEMPLATE:
            extra["chat_template_kwargs"] = {"enable_thinking": on}
            if not on:
                extra.pop("thinking_token_budget", None)
        if self.provider is not None:
            # Viaja en extra_body, que el SDK fusiona al body, sin pisar los parametros de muestreo.
            extra["provider"] = self.provider
        return {**body, "extra_body": extra} if extra else body

    def _limit(self, max_tokens: int | None = None) -> dict:
        """Tope de tokens de salida: la generacion pisa el de la llamada, el del cliente y el del modelo."""
        cap = self.generation.get("max_tokens", self.max_tokens if max_tokens is None else max_tokens)
        if cap is None:
            cap = self.spec.defaults.get("max_tokens")
        return {} if cap is None else {self.spec.dialect.tokens_field: cap}

    @classmethod
    def of(cls, spec: ModelSpec, *, generation=None, thinking: bool | None = None,
           thinking_budget: int | None = None, max_tokens: int | None = None) -> "LLMClient":
        """El cliente de un modelo con los parametros del agente/etapa (app/llm/resolver.py). thinking y
        thinking_budget pisan los defaults del modelo."""
        if thinking is not None:
            spec = replace(spec, defaults={**spec.defaults, "enable_thinking": thinking})
        if thinking_budget is not None:
            spec = replace(spec, thinking_defaults={**spec.thinking_defaults, "thinking_token_budget": thinking_budget})
        return cls(spec, generation=generation, max_tokens=max_tokens)

    def derive(self, **kwargs) -> "LLMClient":
        """Otro cliente sobre el mismo modelo (`of`)."""
        return LLMClient.of(self.spec, **kwargs)

    def _affinity(self, state: ConversationState) -> dict:
        """Header con el id de la conversacion, si el dialecto lo pide (balanceador del servidor propio)."""
        if not self.spec.dialect.affinity:
            return {}
        return {"extra_headers": {"X-Atentina-Conversation-Id": state.conversation_id}}

    @staticmethod
    def _guided(name: str, schema: dict) -> dict:
        return {"response_format": {"type": "json_schema",
                                    "json_schema": {"name": name, "schema": schema, "strict": True}}}

    async def converse(self, workflow: Workflow, state: ConversationState, user_message: str,
                       on_message: Callable[[str], None] | None = None, tools: "TurnTools | None" = None) -> AgentTurn:
        """Un turno: texto libre con la conversacion como mensajes, y function calling con las herramientas de la
        plataforma (end_call, transfer_call; app/llm/platform_tools.py) y las del cliente (tools). Las del cliente
        se ejecutan y se le vuelve a preguntar con el resultado, hasta tools.max_rounds vueltas; al llegar, el
        turno termina con tool_settings.limit_message y solo se aplica un transfer_call de esa vuelta. Una
        herramienta del cliente que el turno no tiene: con tools, vuelve como error y cuenta como vuelta; sin
        tools, no se vuelve a preguntar (el turno sigue con lo que dijo el modelo, o limit_message)."""
        messages = build_turn_messages(workflow, state, user_message)
        definitions = platform_tools.offered(state, workflow, tools.openai_tools() if tools else None,
                                             tools.knowledge if tools else None)
        turn = AgentTurn(assistant_message="")
        said, raw, reasoning = [], [], []
        rounds = 0
        while True:
            request = dict(model=self.model, messages=messages, tools=definitions, tool_choice="auto",
                           **self._limit(), **self.options, **self._affinity(state))
            content, thought, calls, (tokens_in, tokens_out) = await self._converse_once(request, on_message)
            turn.input_tokens += tokens_in
            turn.output_tokens += tokens_out
            said.append(content)
            raw.append(content)
            if thought:
                reasoning.append(thought)
            customer = [c for c in calls if c["name"] not in platform_tools.NAMES]
            if calls:
                raw.append(json.dumps([{"tool": c["name"], "arguments": c["arguments"]} for c in calls],
                                      ensure_ascii=False))
            if customer and tools is None:
                # Sin herramientas del cliente en el turno no hay nada que ejecutar ni nada nuevo para el modelo:
                # volver a preguntarle repetiria el mismo pedido. El turno sigue con lo que dijo, o limit_message.
                turn.trace.append(platform_tools.unavailable([c["name"] for c in customer]))
                platform_tools.apply(turn, calls, state)
                if not content.strip() and turn.status != "completed" and not turn.handoff and not turn.repeat:
                    limit = (workflow.tool_settings or ToolSettings()).limit_message
                    if on_message is not None:
                        on_message(limit)
                    said.append(limit)
                break
            if customer and tools is not None and rounds >= tools.max_rounds:
                limit = tools.settings.limit_message
                tools.trace.append({"kind": "control", "input": ", ".join(c["name"] for c in customer), "ms": 0,
                                    "output": f"tope de {tools.max_rounds} vueltas con herramientas"})
                if on_message is not None:
                    on_message(limit)
                said.append(limit)
                # Una derivacion pedida en esta vuelta se respeta; un end_call, no: el turno no corta en el tope.
                platform_tools.apply(turn, [c for c in calls if c["name"] == platform_tools.TRANSFER_CALL], state)
                break
            if customer and tools is not None:
                rounds += 1
                results = await tools.execute(customer, on_message, spoke=bool(content.strip()))
                messages.append({"role": "assistant", "content": content or None, "tool_calls": [
                    {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                    for c in customer]})
                for call_id, result in results:
                    messages.append({"role": "tool", "tool_call_id": call_id, "content": result})
                # Lo que uso el turno queda en el mensaje: el turno siguiente ve la llamada y su resultado
                # (app/llm/prompt.py, classic_history).
                turn.tools = (turn.tools or []) + tool_history(customer, dict(results))
            platform_tools.apply(turn, calls, state)
            # repeat_last_reply: el turno ya tiene su respuesta (la ultima); no se vuelve a llamar al LLM.
            if not customer or turn.status == "completed" or turn.handoff or turn.repeat:
                break
        turn.assistant_message = " ".join(t.strip() for t in said if t.strip())
        turn.raw = "\n".join(r for r in raw if r)
        turn.reasoning = "".join(reasoning) or None
        return turn

    async def _stream(self, request: dict):
        """El pedido en streaming, con el usage en el ultimo chunk (stream_options) si el servidor lo acepta."""
        if self._base_url in _NO_STREAM_USAGE:
            return await self.client.chat.completions.create(**request, stream=True)
        try:
            return await self.client.chat.completions.create(**request, stream=True,
                                                             stream_options={"include_usage": True})
        except BadRequestError as e:
            if "stream_options" not in str(e):
                raise
            _NO_STREAM_USAGE.add(self._base_url)
            return await self.client.chat.completions.create(**request, stream=True)

    async def _converse_once(self, request: dict, on_message: Callable[[str], None] | None
                             ) -> tuple[str, str | None, list[dict], tuple[int, int]]:
        """Un pedido: el texto (ya pasado al TTS en streaming), el razonamiento, las herramientas que pidio el
        modelo [{id, name, arguments}] y los tokens (entrada, salida)."""
        if on_message is None:
            response = await self.client.chat.completions.create(**request)
            message = response.choices[0].message
            reasoning = getattr(message, "reasoning_content", None) or getattr(message, "reasoning", None)
            calls = [{"id": c.id or f"call_{i}", "name": c.function.name, "arguments": c.function.arguments or "{}"}
                     for i, c in enumerate(getattr(message, "tool_calls", None) or [])]
            return message.content or "", reasoning, calls, usage_of(getattr(response, "usage", None))
        parts, reasoning_parts = [], []
        pending: dict[int, dict] = {}
        usage = (0, 0)
        async for chunk in await self._stream(request):
            if getattr(chunk, "usage", None) is not None:
                usage = usage_of(chunk.usage)
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if text := getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None):
                reasoning_parts.append(text)
            if delta.content:
                parts.append(delta.content)
                on_message(delta.content)
            for tc in getattr(delta, "tool_calls", None) or []:
                slot = pending.setdefault(tc.index if tc.index is not None else len(pending),
                                          {"id": "", "name": "", "arguments": ""})
                if tc.id:
                    slot["id"] = tc.id
                if tc.function is not None:
                    slot["name"] += tc.function.name or ""
                    slot["arguments"] += tc.function.arguments or ""
        calls = [{**c, "id": c["id"] or f"call_{i}", "arguments": c["arguments"] or "{}"}
                 for i, c in sorted(pending.items()) if c["name"]]
        return "".join(parts), "".join(reasoning_parts) or None, calls, usage

    async def extract(self, workflow: Workflow, state: ConversationState) -> Extraction:
        """Los datos del usuario segun toda la conversacion."""
        response = await self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": analysis_system_prompt(workflow, state)},
                      {"role": "user", "content": build_extraction_prompt(workflow, state)}],
            **self._guided("extraction", extraction_schema(workflow)), **self._limit(), **self.options,
            **self._affinity(state))
        message = response.choices[0].message
        reasoning = getattr(message, "reasoning_content", None) or getattr(message, "reasoning", None)
        content = message.content or ""
        tokens_in, tokens_out = usage_of(getattr(response, "usage", None))
        return parse_extraction(content, reasoning=reasoning, input_tokens=tokens_in, output_tokens=tokens_out)

    async def structured(self, messages: list[dict], schema: dict, name: str = "step",
                         thinking: bool | None = None, budget: int | None = None,
                         max_tokens: int | None = None) -> tuple[str, str | None]:
        """Un pedido con salida JSON guiada (resumen de una derivacion, prueba de una conexion). Devuelve el JSON
        y el razonamiento. thinking: pisa el del cliente para este pedido."""
        message = (await self.client.chat.completions.create(
            model=self.model, messages=messages, **self._guided(name, schema), **self._limit(max_tokens),
            **self._options(thinking=thinking, budget=budget))).choices[0].message
        reasoning = getattr(message, "reasoning_content", None) or getattr(message, "reasoning", None)
        return message.content or "", reasoning

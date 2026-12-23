from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query
from sqlalchemy import select

from ...agents.templates import (
    fill_template,
    objective_of,
    prompt_objective,
    template_data,
    template_ids,
)
from ...conversation import opening_audio
from ...conversation.models import WEB_CHAT_CHANNEL, ConversationState, Workflow
from ...llm import platform_tools
from ...llm.prompt import build_system_prompt
from ...models import Agent, AgentVersion, PhoneNumber, User, WaAccount
from ...services import agents as service
from ...services import call_links, field_filters, web_widgets
from ...services import handoff as handoff_service
from ...services import knowledge as knowledge_service
from ...services import tools as tools_service
from ...services.errors import Invalid, NotFound
from ...services.llm_warnings import llm_warnings
from ...tools.schema import channel_shows_media, openai_tool
from ..deps import DB, ClientAdminPrincipal, CurrentPrincipal, scoped_client_id
from ..schemas import (
    AgentCreate,
    AgentDetail,
    AgentOut,
    AgentPublished,
    AgentUpdate,
    AgentVersionOut,
    AnalysisFieldOut,
    DefinitionIn,
    PromptIn,
    PromptOut,
    TemplateOut,
    ValidationOut,
)
from .clients import get_client

router = APIRouter(tags=["agents"])


def _out(agent: Agent, detail: bool = False, call_link_url: str | None = None,
         published: AgentPublished | None = None) -> AgentOut:
    d = agent.definition
    if published is not None:
        call_link_url = published.call_link_url
    data = {"id": agent.id, "client_id": agent.client_id, "name": agent.name, "slug": agent.slug,
            "description": agent.description, "version": agent.version, "archived": agent.archived_at is not None,
            "own_agent": bool(d.get("external")), "voice": (d.get("agent") or {}).get("voice"),
            "objective": objective_of(d), "call_link_url": call_link_url, "published": published,
            "created_at": agent.created_at, "updated_at": agent.updated_at}
    return AgentDetail(**data, definition=d) if detail else AgentOut(**data)


def _published(db, agent_ids: list[str]) -> dict[str, AgentPublished]:
    """Donde esta publicado cada agente, en una consulta por tabla (sin N+1)."""
    links = call_links.urls_by_agent(db, agent_ids)
    chats = web_widgets.active_agent_ids(db, agent_ids)
    phones: dict[str, list[str]] = {}
    whatsapp: dict[str, list[str]] = {}
    if agent_ids:
        rows = db.execute(select(PhoneNumber.agent_id, PhoneNumber.e164)
                          .where(PhoneNumber.agent_id.in_(agent_ids)).order_by(PhoneNumber.e164))
        for agent_id, e164 in rows:
            phones.setdefault(agent_id, []).append(e164)
        rows = db.execute(select(WaAccount.agent_id, WaAccount.display_phone_number)
                          .where(WaAccount.agent_id.in_(agent_ids), WaAccount.archived_at.is_(None))
                          .order_by(WaAccount.display_phone_number))
        for agent_id, number in rows:
            whatsapp.setdefault(agent_id, []).append(number)
    return {agent_id: AgentPublished(phone_numbers=phones.get(agent_id, []),
                                     whatsapp_numbers=whatsapp.get(agent_id, []),
                                     call_link_url=links.get(agent_id), web_chat=agent_id in chats)
            for agent_id in agent_ids}


def get_agent(db, p, agent_id: str) -> Agent:
    agent = db.get(Agent, agent_id)
    if agent is None or not p.can_access(agent.client_id):
        raise NotFound("Agente inexistente")
    return agent


def field_conditions(db, p, agent_id: str | None, raw: list[str] | None) -> list:
    """Los filtros `field` de una lista de conversaciones. Exigen `agent_id` (404 si no es accesible)."""
    if not raw:
        return []
    if not agent_id:
        raise Invalid("El filtro por datos del análisis necesita agent_id", "field_filter_needs_agent")
    get_agent(db, p, agent_id)
    return field_filters.parse(db, agent_id, raw)


FieldQuery = Annotated[list[str] | None, Query(description=(
    "Filtro por un dato del análisis, repetible (AND, hasta 5): `nombre:operador[:valor]`. Operadores: "
    "string/email: contains, eq, present, empty; phone: contains, present, empty; integer: eq, gte, lte, "
    "present, empty; boolean: eq (true/false), present, empty; choice: eq, present, empty. Exige `agent_id`; "
    "los nombres y tipos, en GET /agents/{agent_id}/analysis-fields"))]


@router.get("/agents/schema", response_model=dict)
def definition_schema(_: CurrentPrincipal):
    """JSON Schema de la definicion de un agente (para el editor de la UI)."""
    return Workflow.model_json_schema()


@router.post("/agents/validate", response_model=ValidationOut)
def validate_definition(body: DefinitionIn, p: CurrentPrincipal, db: DB):
    """Valida una definicion sin guardarla. id y version los pone la app. Con la definicion valida, `warnings`
    lleva los avisos del modelo de lenguaje (no bloquean): solo de conexiones que el principal puede ver."""
    try:
        normalized = service.normalize_definition(body.definition, body.definition.get("id") or "borrador", 1)
    except Invalid as e:
        return ValidationOut(valid=False, errors=e.details or [{"path": "", "message": e.message}])
    return ValidationOut(valid=True, warnings=llm_warnings(db, normalized, p.can_access))


@router.post("/agents/prompt", response_model=PromptOut)
def preview_prompt(body: PromptIn, p: CurrentPrincipal, db: DB):
    """El prompt de sistema y las herramientas que arma el motor con esta definicion (sin guardarla), con las
    mismas funciones que una conversacion. Con tu propio agente, el system es solo el opcional que se antepone a
    la conversacion (el prompt es del cliente) y las herramientas, solo las de la plataforma. Con `agent_id` (404
    si no es accesible): las herramientas del cliente de ese agente que la definicion nombra y sus areas activas
    (transfer_call; ninguna en el chat web, que no deriva). Sin el, nada que dependa de la cuenta. De las
    herramientas del cliente sale solo lo que ve el modelo, nunca credenciales ni valores fijos."""
    w = Workflow.model_validate(service.normalize_definition(body.definition, body.definition.get("id") or "borrador", 1))
    agent = get_agent(db, p, body.agent_id) if body.agent_id else None
    state = ConversationState(conversation_id="vista-previa", agent_id=w.id, channel=body.channel, fields={},
                              client_id=agent.client_id if agent else None)
    client_tools = None
    knowledge = None
    if agent is not None:
        if body.channel != WEB_CHAT_CHANNEL:
            state.progress.handoff_areas = handoff_service.call_areas(db, agent.client_id, w.handoff, body.channel)
        if w.external is None:
            shows_media = channel_shows_media(body.channel)
            client_tools = [openai_tool(spec.slug, spec.tool, shows_media=shows_media)
                            for spec in tools_service.agent_tool_specs(db, agent.client_id, w)]
        if w.knowledge is not None:
            knowledge = knowledge_service.agent_bases(db, agent.client_id, w.knowledge.bases)
            if channel_shows_media(body.channel) and knowledge:
                state.progress.knowledge_send_media = knowledge_service.bases_have_media(
                    db, agent.client_id, [b["slug"] for b in knowledge])
    tools = platform_tools.model_tools(state, w, client_tools, knowledge)
    if w.external is not None:
        return PromptOut(system=w.external.system or "", tools=tools)
    return PromptOut(system=build_system_prompt(w, body.channel), tools=tools)


@router.get("/agent-templates", response_model=list[TemplateOut])
def list_templates(_: CurrentPrincipal):
    out = []
    for tid in template_ids():
        w = Workflow.model_validate(fill_template(template_data(tid), "la empresa"))
        out.append(TemplateOut(id=tid, agent=w.agent.name, voice=w.agent.voice, objective=prompt_objective(w.prompt)))
    return out


@router.get("/agent-templates/{template_id}", response_model=dict)
def get_template(template_id: str, _: CurrentPrincipal):
    try:
        return template_data(template_id)
    except KeyError:
        raise NotFound("Plantilla inexistente") from None


@router.get("/agents", response_model=list[AgentOut])
def list_agents(p: CurrentPrincipal, db: DB, client_id: str | None = None, include_archived: bool = False):
    q = select(Agent).order_by(Agent.name)
    if cid := scoped_client_id(p, client_id):
        q = q.where(Agent.client_id == cid)
    if not include_archived:
        q = q.where(Agent.archived_at.is_(None))
    agents = list(db.scalars(q))
    published = _published(db, [a.id for a in agents])
    return [_out(a, published=published.get(a.id)) for a in agents]


@router.post("/agents", response_model=AgentDetail, status_code=201)
def create_agent(body: AgentCreate, p: ClientAdminPrincipal, db: DB, background: BackgroundTasks):
    """Admin: en el cliente de client_id. Usuario o API key de un cliente: en el suyo
    (client_id se puede omitir; el de otro cliente da 404)."""
    client_id = body.client_id or p.client_id
    if not client_id:
        raise Invalid("Falta client_id")
    client = get_client(db, p, client_id)
    agent = service.create_agent(db, client, body.name, body.slug, body.description, body.definition,
                                 body.template_id, p.id if p.kind == "user" else None, body.voice)
    db.commit()
    _pregenerate_opening(background, agent)
    return _out(agent, detail=True).model_copy(
        update={"warnings": llm_warnings(db, agent.definition, lambda c: c == agent.client_id)})


@router.get("/agents/{agent_id}/analysis-fields", response_model=list[AnalysisFieldOut])
def analysis_fields(agent_id: str, p: CurrentPrincipal, db: DB):
    """Los datos del análisis del agente de todas sus versiones (vigentes primero), para filtrar las
    conversaciones con `field`."""
    return field_filters.catalog(db, get_agent(db, p, agent_id).id)


@router.get("/agents/{agent_id}", response_model=AgentDetail)
def read_agent(agent_id: str, p: CurrentPrincipal, db: DB):
    return _out(get_agent(db, p, agent_id), detail=True)


@router.patch("/agents/{agent_id}", response_model=AgentDetail)
def update_agent(agent_id: str, body: AgentUpdate, p: ClientAdminPrincipal, db: DB):
    agent = get_agent(db, p, agent_id)
    data = body.model_dump(exclude_unset=True, exclude_none=True)
    if "archived" in data:
        service.set_archived(agent, data.pop("archived"))
    for k, v in data.items():
        setattr(agent, k, v)
    db.commit()
    return _out(agent, detail=True)


@router.put("/agents/{agent_id}/definition", response_model=AgentDetail)
def update_definition(agent_id: str, body: DefinitionIn, p: ClientAdminPrincipal, db: DB,
                      background: BackgroundTasks):
    """Guarda la definicion como version nueva (si cambio). Las llamadas en curso
    siguen con la version con que empezaron. `warnings`: los avisos del modelo guardado (no bloquean)."""
    agent = service.update_definition(db, get_agent(db, p, agent_id), body.definition,
                                      p.id if p.kind == "user" else None)
    db.commit()
    _pregenerate_opening(background, agent)
    return _out(agent, detail=True).model_copy(
        update={"warnings": llm_warnings(db, agent.definition, lambda c: c == agent.client_id)})


def _pregenerate_opening(background: BackgroundTasks, agent: Agent) -> None:
    """first_message_audio: sintetiza el primer mensaje de la version vigente despues de responder
    (hasta que este, las llamadas la sintetizan en vivo)."""
    workflow = Workflow.model_validate(agent.definition)
    if opening_audio.wanted(workflow):
        background.add_task(opening_audio.generate, agent.id, workflow)


@router.delete("/agents/{agent_id}", status_code=204)
def delete_agent(agent_id: str, p: ClientAdminPrincipal, db: DB):
    agent = get_agent(db, p, agent_id)
    agent_uuid = agent.id
    service.delete_agent(db, agent)
    db.commit()
    opening_audio.delete(agent_uuid)


@router.get("/agents/{agent_id}/versions", response_model=list[AgentVersionOut])
def list_versions(agent_id: str, p: CurrentPrincipal, db: DB):
    agent = get_agent(db, p, agent_id)
    rows = db.execute(select(AgentVersion, User.email).outerjoin(User, User.id == AgentVersion.created_by)
                      .where(AgentVersion.agent_id == agent.id).order_by(AgentVersion.version.desc()))
    return [AgentVersionOut(version=v.version, created_at=v.created_at, created_by=v.created_by,
                            created_by_email=email) for v, email in rows]


@router.get("/agents/{agent_id}/versions/{version}", response_model=AgentVersionOut)
def read_version(agent_id: str, version: int, p: CurrentPrincipal, db: DB):
    agent = get_agent(db, p, agent_id)
    v = db.get(AgentVersion, (agent.id, version))
    if v is None:
        raise NotFound("Versión inexistente")
    author = db.get(User, v.created_by) if v.created_by else None
    return AgentVersionOut.model_validate(v).model_copy(update={"created_by_email": author.email if author else None})

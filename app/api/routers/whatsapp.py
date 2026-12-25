"""Numeros de WhatsApp conectados (wa_accounts): cada uno lo atiende un agente del cliente.

- Admin: ve y administra todas; alta manual (numeros de nuestro portafolio) y token.
- Usuario del cliente: conecta los suyos por Embedded Signup (/signup), elige el agente y quien atiende el
  numero (attendance: agent u owner), los activa o desactiva, reintenta el registro, maneja sus plantillas y el ruteo por
  contacto (PUT /routes: los contactos de cada regla los atiende ese agente, en mensajes
  y llamadas de WhatsApp, en vez del agente por defecto de la cuenta). Una cuenta de
  otro cliente da 404; registro, /refresh y plantillas en una cuenta sin token propio
  (alta manual, token de nuestro portafolio), 403.
- Envío por API (POST /accounts/{id}/messages): Admin del cliente o API key; plantilla con token propio (cuenta de
  Meta) o texto en una cuenta por QR (app/whatsapp/api_send.py).
No hay DELETE (las conversaciones le hacen RESTRICT): se desactiva o se archiva (POST /archive).
El token y el PIN nunca salen en una respuesta (solo has_token y has_pin).
Flujo de mensajes: app/whatsapp/service.py; alta: app/whatsapp/signup.py; plan en
docs/features/WHATSAPP.md.
"""
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Response
from sqlalchemy import select

from ...config import settings
from ...models import Agent, Campaign, Client, HandoffArea, WaAccount, WaRoute, WaThread
from ...services import legal as legal_service
from ...services import limits, phones, wa_routing
from ...services.errors import Conflict, Forbidden, Invalid, NotFound
from ...services.ratelimit import Limit
from ...services.security import Principal
from ...whatsapp import api_send, archive, handoffs, own_app, qr, signup, store
from ...whatsapp import campaigns as wa_campaigns
from ...whatsapp.service import WhatsAppService, get_service
from ..deps import (
    DB,
    ClientAdminPrincipal,
    CurrentPrincipal,
    UserPrincipal,
    rate_limit,
    scoped_client_id,
)
from ..schemas import (
    WaAccountIn,
    WaAccountOut,
    WaAccountPatch,
    WaConfigOut,
    WaOwnAppIn,
    WaRegisterIn,
    WaRouteIn,
    WaRouteOut,
    WaSendIn,
    WaSendOut,
    WaSignupIn,
    WaTemplateCreated,
    WaTemplateEditIn,
    WaTemplateIn,
    WaTemplateOut,
)

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

# Lo que puede cambiar un usuario del cliente en su cuenta (el resto es de admin).
CLIENT_PATCH_FIELDS = {"agent_id", "name", "attendance", "active", "show_owner_messages", "answer_calls"}

signup_limit = rate_limit("wa_signup", lambda: Limit(settings.wa_signup_per_hour, 3600), per="client",
                          message="Demasiados intentos de conectar WhatsApp. Probá en una hora.")
# Meta corta el registro tras varios PIN incorrectos (133016): el reintento tambien tiene tope.
register_limit = rate_limit("wa_register", lambda: Limit(settings.wa_signup_per_hour, 3600), per="client",
                            message="Demasiados reintentos de registro. Probá en una hora.")
templates_limit = rate_limit("wa_templates", lambda: Limit(settings.wa_templates_per_hour, 3600), per="client",
                             message="Demasiadas operaciones con plantillas. Probá en una hora.")
# Envíos por API: cuenta también los rechazados (un número inválido repetido es abuso igual).
send_limit = rate_limit("wa_api_send", lambda: Limit(settings.wa_api_sends_per_hour, 3600), per="client",
                        message="Demasiados envíos de WhatsApp por API. Probá en una hora.")


def _route_out(db, r: WaRoute) -> WaRouteOut:
    agent = db.get(Agent, r.agent_id)
    return WaRouteOut(agent_id=r.agent_id, agent_name=agent.name if agent else None,
                      contacts=list(r.contacts or []))


def _out(db, a: WaAccount) -> WaAccountOut:
    agent = db.get(Agent, a.agent_id)
    client = db.get(Client, a.client_id)
    return WaAccountOut(
        id=a.id, client_id=a.client_id, client_name=client.name if client else None, agent_id=a.agent_id,
        agent_name=agent.name if agent else None, phone_number_id=a.phone_number_id, waba_id=a.waba_id,
        business_id=a.business_id, display_phone_number=a.display_phone_number, name=a.name,
        has_token=bool(a.access_token), has_pin=bool(a.pin_enc), active=a.active, attendance=a.attendance,
        show_owner_messages=a.show_owner_messages, answer_calls=a.answer_calls, on_biz_app=a.on_biz_app,
        status=a.status,
        status_reason=a.status_reason, status_changed_at=a.status_changed_at, quality_rating=a.quality_rating,
        messaging_limit=a.messaging_limit, source=a.source, webhook_url=own_app.webhook_url(a),
        verify_token=own_app.verify_token_for(a) if a.webhook_key else None, has_app_secret=bool(a.app_secret),
        routes=[_route_out(db, r) for r in wa_routing.routes_for(db, a.id)],
        created_at=a.created_at, updated_at=a.updated_at)


def _get(db, account_id: str, p: Principal) -> WaAccount:
    """La cuenta, si quien pide puede verla. La de otro cliente da 404 (no se revela)."""
    a = store.get_account(db, account_id)
    if a is None or not p.can_access(a.client_id):
        raise NotFound("Cuenta de WhatsApp inexistente")
    return a


def _get_managed(db, account_id: str, p: Principal) -> WaAccount:
    """Para registro, datos de Meta y plantillas. Sin token propio la cuenta usa
    WA_ACCESS_TOKEN, el de nuestro portafolio (WABA compartida, PIN de .env): solo admin (o un admin
    que entró como el cliente)."""
    a = _get(db, account_id, p)
    if a.source == qr.SOURCE:
        raise Conflict("Las cuentas de WhatsApp por QR (no oficial) no se administran con Meta", code="account_is_qr")
    if not (p.is_admin or p.support) and not store.has_own_token(a):
        raise Forbidden("Este número usa la cuenta de WhatsApp de la plataforma: lo administra un admin")
    return a


def _get_sender(db, account_id: str, p: Principal) -> WaAccount:
    """Para las campañas de WhatsApp: con una cuenta QR, `_get` (el Admin del cliente ya lo exige la ruta);
    con una de Meta, como las plantillas (`_get_managed`)."""
    a = _get(db, account_id, p)
    return a if a.source == qr.SOURCE else _get_managed(db, account_id, p)


def _managed_account(account_id: str, p: ClientAdminPrincipal, db: DB) -> WaAccount:
    """Dependencia: corre _get_managed antes de que FastAPI valide el body del endpoint."""
    return _get_managed(db, account_id, p)


CAMPAIGN_LIVE_STATUSES = wa_campaigns.LIVE_STATUSES


def _template_usages(db, account: WaAccount, name: str, language: str) -> list[dict]:
    """Quién usa la plantilla (campañas vivas y áreas de la cuenta): borrarla rompe el
    envío, que va por nombre en cada mensaje. [{kind: campaign|area, id, name}]."""
    usages: list[dict] = []
    for c in db.scalars(select(Campaign).where(
            Campaign.client_id == account.client_id, Campaign.account_id == account.id,
            Campaign.template_name == name, Campaign.template_language == language,
            Campaign.status.in_(CAMPAIGN_LIVE_STATUSES))):
        usages.append({"kind": "campaign", "id": c.id, "name": c.name})
    for area in db.scalars(select(HandoffArea).where(HandoffArea.client_id == account.client_id)):
        wa = area.whatsapp or {}
        if wa.get("account_id") != account.id:
            continue
        if any((wa.get(key) or {}).get("name") == name and (wa.get(key) or {}).get("language") == language
               for key in ("template", "call_template", "accept_template")):
            usages.append({"kind": "area", "id": area.id, "name": area.name})
    return usages


@router.get("/config", response_model=WaConfigOut)
def get_config(_: UserPrincipal):
    """Datos publicos para lanzar Embedded Signup (app_id y config_id no son secretos) y si WhatsApp por QR
    (no oficial) esta disponible."""
    problem = signup.config_problem()
    qr_risk = legal_service.whatsapp_qr_version() if qr.enabled() else None
    return WaConfigOut(enabled=problem is None, reason=problem, app_id=settings.wa_app_id or None,
                       config_id=settings.wa_config_id or None, graph_version=settings.wa_graph_version,
                       sdk_locale=settings.wa_sdk_locale, coexistence=settings.wa_coexistence, qr=qr.enabled(),
                       qr_calls=qr.calls_enabled(),
                       qr_risk_url=qr_risk.url if qr_risk else None,
                       qr_risk_statement=legal_service.WHATSAPP_QR_STATEMENT if qr_risk else None)


@router.get("/accounts", response_model=list[WaAccountOut])
def list_accounts(p: CurrentPrincipal, db: DB, client_id: str | None = None):
    return [_out(db, a) for a in store.list_accounts(db, scoped_client_id(p, client_id))]


@router.post("/accounts", response_model=WaAccountOut, status_code=201)
def create_account(body: WaAccountIn, p: ClientAdminPrincipal, db: DB):
    """Alta manual (un numero de nuestra WABA): admin, o un admin que entró como el cliente (va a ese cliente).
    409 si el phone_number_id ya esta, 404 si el agente no es del cliente. El token se guarda cifrado (503 sin
    WA_TOKEN_KEY)."""
    if not (p.is_admin or p.support):
        raise Forbidden("Requiere rol admin")
    data = body.model_dump()
    if p.support:
        data["client_id"] = p.client_id
    a = store.create_account(db, **data)
    db.commit()
    return _out(db, a)


@router.patch("/accounts/{account_id}", response_model=WaAccountOut)
async def update_account(account_id: str, body: WaAccountPatch, p: ClientAdminPrincipal, db: DB):
    """access_token "" o null lo borra (vuelve a WA_ACCESS_TOKEN). Usuario del cliente:
    solo agent_id, name, attendance, active, show_owner_messages y answer_calls (solo cuenta QR). En una cuenta QR
    los campos de admin dan 409 account_is_qr;
    active=false cierra la sesion en el sidecar y active=true vuelve a chequear cliente y cupo (409 client_inactive)
    y queda disconnected."""
    a = _get(db, account_id, p)
    changes = body.model_dump(exclude_unset=True)
    if a.source == qr.SOURCE and set(changes) - CLIENT_PATCH_FIELDS:
        raise Conflict("Las cuentas de WhatsApp por QR (no oficial) no se administran con Meta", code="account_is_qr")
    if not (p.is_admin or p.support) and set(changes) - CLIENT_PATCH_FIELDS:
        raise Forbidden("Solo un admin puede cambiar " + ", ".join(sorted(set(changes) - CLIENT_PATCH_FIELDS)))
    # Columnas NOT NULL: null es "sin cambio". El token si se puede borrar.
    changes = {k: v for k, v in changes.items() if v is not None or k == "access_token"}
    if "answer_calls" in changes:
        if a.source != qr.SOURCE:
            raise Conflict("Atender llamadas es solo de las cuentas de WhatsApp por QR", code="account_is_not_qr")
        if changes["answer_calls"] and not qr.calls_enabled():     # apagar siempre se permite
            raise Conflict("Las llamadas de WhatsApp por QR no están habilitadas", code="calls_disabled")
    if a.source != qr.SOURCE:
        # Reactivar o cambiar el numero visible no puede dejar el mismo numero activo en una cuenta QR.
        number = changes.get("display_phone_number", a.display_phone_number)
        if (not a.active and changes.get("active") is True) or "display_phone_number" in changes:
            store.check_number_free(db, number, exclude_id=a.id)
    if a.source == qr.SOURCE:
        if changes.get("active") is False:
            changes.pop("active")
            if changes:
                store.update_account(db, a, **changes)
            await qr.deactivate(db, a)
            return _out(db, a)
        if changes.get("active") is True:
            qr.ensure_linkable(db, a, reactivating=True)
            limits.check_wa_qr(db, a.client_id, exclude_account_id=a.id)
            changes.pop("active")
            reactivated = not a.active
            store.update_account(db, a, active=True, **changes)
            if reactivated:
                # La sesion en el sidecar se cerro al desactivar: queda desconectada hasta volver a vincular.
                store.mark_status(db, a, "disconnected", None)
            db.commit()
            return _out(db, a)
    store.update_account(db, a, **changes)
    db.commit()
    return _out(db, a)


@router.post("/accounts/{account_id}/deactivate", response_model=WaAccountOut)
async def deactivate_account(account_id: str, p: ClientAdminPrincipal, db: DB):
    """Deja de responder los mensajes que lleguen a ese numero (quedan ignored). En una cuenta QR pide el DELETE
    de la sesion al sidecar (si no responde, se loguea)."""
    a = _get(db, account_id, p)
    if a.source == qr.SOURCE:
        await qr.deactivate(db, a)
    else:
        store.update_account(db, a, active=False)
        db.commit()
    return _out(db, a)


@router.post("/accounts/{account_id}/archive", status_code=204)
async def archive_account(account_id: str, p: ClientAdminPrincipal, db: DB, background: BackgroundTasks,
                          service: Annotated[WhatsAppService, Depends(get_service)]):
    """Archiva el numero (baja logica, sin desarchivar): deja de atender y de listarse, libera el numero (se puede
    volver a conectar en una cuenta nueva) y el cupo QR. Conversaciones, mensajes, campañas y reportes quedan como
    estaban. Cierra las conversaciones abiertas y las derivaciones en curso, borra las reglas de ruteo y los
    secretos (token, app secret, verify token y la URL de webhook de own_app); conserva el PIN. Despues de
    responder: QR pide el DELETE de la sesion al sidecar; embedded_signup y coexistence con token propio desuscriben
    la app de la WABA en Meta si ningun otro numero vivo la usa; manual y own_app no llaman a Meta. No da de baja el
    numero en Meta (deregister). 409 account_in_use con los usos (errors: [{kind: campaign|followup|area|platform,
    id, name}]); 404 si es de otro cliente o ya esta archivada."""
    a = _get(db, account_id, p)
    done = archive.archive(db, a.id, service.close_thread)
    db.commit()
    for conversation_id in done.conversation_ids:
        service.end(conversation_id)
    archive.after_commit(background, a, done)
    return Response(status_code=204)


@router.put("/accounts/{account_id}/routes", response_model=list[WaRouteOut])
def set_account_routes(account_id: str, body: list[WaRouteIn], p: ClientAdminPrincipal, db: DB):
    """Reemplaza el ruteo por contacto de la cuenta: los contactos de cada regla los atiende
    ese agente, en los mensajes y las llamadas de WhatsApp, en vez del agente por defecto.
    409 si un contacto esta en dos reglas; 422 con agente ajeno, archivado o regla vacia."""
    a = _get(db, account_id, p)
    routes = wa_routing.set_routes(db, a, [(r.agent_id, r.contacts) for r in body])
    db.commit()
    return [_route_out(db, r) for r in routes]


@router.post("/accounts/own-app", response_model=WaAccountOut, status_code=201,
             dependencies=[Depends(signup_limit)])
async def connect_own_app(body: WaOwnAppIn, p: ClientAdminPrincipal, db: DB):
    """Conecta un número con la app de Meta propia del cliente (docs/ARQUITECTURA.md): valida
    con Meta que el número sea de la WABA, suscribe su app a la WABA y devuelve la URL de webhook y el verify
    token para pegar en su app. 201 también si quedó `pending` (falló la suscripción: ver status_reason).
    409 si el número es de otra cuenta; 400 signup_mismatch si no es de esa WABA."""
    client_id = scoped_client_id(p, body.client_id)
    if not client_id:
        raise Invalid("Falta client_id")
    a = await own_app.connect(db, client_id=client_id, agent_id=body.agent_id, phone_number_id=body.phone_number_id,
                              waba_id=body.waba_id, access_token=body.access_token, app_secret=body.app_secret,
                              attendance=body.attendance, user_id=p.id)
    return _out(db, a)


@router.post("/signup", response_model=WaAccountOut, status_code=201, dependencies=[Depends(signup_limit)])
async def signup_account(body: WaSignupIn, p: ClientAdminPrincipal, db: DB):
    """Embedded Signup: cambia el codigo por el token del cliente, suscribe la app a su
    WABA, registra el numero y guarda la cuenta. 201 tambien si quedo `pending` (fallo
    la suscripcion o el registro: ver status_reason y reintentar con /register).
    409 si el numero es de otro cliente; 400 signup_code_expired si el codigo vencio."""
    client_id = body.client_id if p.is_admin else p.client_id
    if not client_id:
        raise NotFound("Falta client_id")
    a = await signup.connect(db, client_id=client_id, agent_id=body.agent_id, code=body.code,
                             waba_id=body.waba_id, phone_number_id=body.phone_number_id, event=body.event,
                             business_id=body.business_id, pin=body.pin, attendance=body.attendance, user_id=p.id,
                             show_owner_messages=(body.show_owner_messages
                                                  if "show_owner_messages" in body.model_fields_set else None))
    return _out(db, a)


@router.post("/accounts/{account_id}/register", response_model=WaAccountOut,
             dependencies=[Depends(register_limit)])
async def register_account(body: WaRegisterIn, a: Annotated[WaAccount, Depends(_managed_account)], db: DB):
    """Reintenta la suscripcion y el registro (cuenta pending). PIN: el pedido, el
    guardado o uno nuevo."""
    await signup.retry_register(db, a, body.pin)
    return _out(db, a)


@router.post("/accounts/{account_id}/refresh", response_model=WaAccountOut)
async def refresh_account(account_id: str, p: ClientAdminPrincipal, db: DB):
    """Relee el numero visible y la calidad en Meta. Un token rechazado la desconecta."""
    a = _get_managed(db, account_id, p)
    await signup.refresh(db, a)
    return _out(db, a)


@router.get("/accounts/{account_id}/templates", response_model=list[WaTemplateOut])
async def list_templates(account_id: str, p: CurrentPrincipal, db: DB):
    """Plantillas de la WABA de la cuenta, en vivo desde Meta (con estado de aprobacion)."""
    a = _get_managed(db, account_id, p)
    out = []
    for t in await signup.list_templates(db, a):
        if not t.get("id") or not t.get("name"):
            continue
        out.append(WaTemplateOut(
            id=str(t["id"]), name=str(t["name"]), language=str(t.get("language") or ""),
            category=str(t.get("category") or ""), status=str(t.get("status") or ""),
            rejected_reason=(str(t["rejected_reason"]) if t.get("rejected_reason") not in (None, "NONE") else None),
            components=[c for c in t.get("components") or [] if isinstance(c, dict)]))
    return out


@router.post("/accounts/{account_id}/templates", response_model=WaTemplateCreated, status_code=201,
             dependencies=[Depends(templates_limit)])
async def create_template(account_id: str, body: WaTemplateIn, p: CurrentPrincipal, db: DB):
    """Crea una plantilla en la WABA de la cuenta. Meta la revisa: queda PENDING."""
    a = _get_managed(db, account_id, p)
    payload = signup.template_payload(**body.model_dump())
    result = await signup.create_template(db, a, payload)
    return WaTemplateCreated(id=str(result.get("id") or ""), status=result.get("status"),
                             category=result.get("category"))


@router.put("/accounts/{account_id}/templates/{template_id}", status_code=204,
            dependencies=[Depends(templates_limit)])
async def edit_template(account_id: str, template_id: str, body: WaTemplateEditIn,
                        p: CurrentPrincipal, db: DB):
    """Edita una plantilla de la WABA de la cuenta, en Meta y en el lugar: mismo id, nombre
    e idioma; reemplaza todos los componentes, nunca parcial. Meta la re-revisa: una aprobada
    editada queda REJECTED si falla la revisión (la versión anterior no vuelve) y solo se
    edita 1 vez por 24 h; fuera de APPROVED/REJECTED/PAUSED lo rechaza Meta."""
    a = _get_managed(db, account_id, p)
    payload = signup.template_edit_payload(**body.model_dump())
    await signup.edit_template(db, a, template_id, payload)


@router.delete("/accounts/{account_id}/templates/{template_id}", status_code=204,
               dependencies=[Depends(templates_limit)])
async def delete_template(account_id: str, template_id: str, p: CurrentPrincipal, db: DB,
                          force: bool = False):
    """Borra una plantilla de la WABA de la cuenta, por id. Si la usa una campaña viva o un
    área de la cuenta, 409 template_in_use con los usos (errors: [{kind, id, name}]);
    force=true borra igual. Borrar una aprobada bloquea crear otra con el mismo nombre por
    30 días."""
    a = _get_managed(db, account_id, p)
    template = await signup.get_template(db, a, template_id)
    if not force:
        usages = _template_usages(db, a, str(template.get("name") or ""), str(template.get("language") or ""))
        if usages:
            raise Conflict("La usa: " + ", ".join(
                f"{'campaña' if u['kind'] == 'campaign' else 'área'} {u['name']}" for u in usages),
                code="template_in_use", details=usages)
    await signup.delete_template(db, a, template_id)


@router.post("/accounts/{account_id}/messages", response_model=WaSendOut, status_code=201,
             dependencies=[Depends(send_limit)])
async def send_message(account_id: str, body: WaSendIn, p: ClientAdminPrincipal, db: DB, response: Response,
                       idempotency_key: Annotated[str | None, Header(
                           alias="Idempotency-Key", min_length=1, max_length=255, pattern=r"^[\x20-\x7e]+$")] = None):
    """Envía una plantilla UTILITY aprobada de la cuenta (cuenta de Meta) o un texto (cuenta de WhatsApp por QR),
    fuera de una conversación (el sistema del cliente confirma una reserva, un pago). Con una cuenta de Meta, solo
    números conectados con token propio (403 account_not_own); con una por QR, text de 1 a 4096 caracteres. 422
    invalid_phone, text_not_supported, template_not_supported, template_not_utility o template_params; 409
    recipient_opted_out (queda la fila not_sent), account_unavailable o idempotency_conflict; 429 send_limit (por QR,
    el sidecar llegó a su tope); 503 channel_unavailable (QR no vinculado o canal no disponible) o wa_token_key_missing;
    502 meta_rejected (el canal respondió con un error: fila failed), meta_error (al listar plantillas) o meta_timeout
    (sin respuesta: pudo haber salido; sin fila). Idempotency-Key: el mismo envío en 24 h devuelve el primero con 200
    y replayed=true, sin mandarlo de nuevo."""
    a = _get(db, account_id, p)
    sent = await api_send.send(db, a, to=body.to, template=body.template, text=body.text, language=body.language,
                               params=body.params, idempotency_key=idempotency_key)
    m = sent.message
    if sent.replayed:
        response.status_code = 200
    return WaSendOut(id=m.id, wamid=m.wamid, status=m.status, to=phones.from_wa_id(m.wa_id), replayed=sent.replayed)


@router.post("/threads/{conversation_id}/close", status_code=204)
async def close_thread(conversation_id: str, p: CurrentPrincipal, db: DB,
                       service: Annotated[WhatsAppService, Depends(get_service)]):
    """Cierra una conversacion de WhatsApp: el proximo mensaje del contacto empieza otra, con la
    version vigente del agente. Esta queda en el historial. Es su fin, como el corte de una
    llamada (extraccion final del clasico). Cerrar una ya cerrada solo corta el reenvio al operador,
    si sigue vigente: es la salida manual de una emergencia ya tomada."""
    thread = db.get(WaThread, conversation_id)
    if thread is None or not p.can_access(thread.client_id):
        raise NotFound("Conversación de WhatsApp inexistente")
    handoffs.stop_relay(db, conversation_id)
    if thread.closed_at is not None:
        db.commit()
        return
    service.close_thread(db, thread)
    db.commit()
    service.end(conversation_id)

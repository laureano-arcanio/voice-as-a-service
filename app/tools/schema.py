"""Formato de una herramienta del cliente (docs/features/HERRAMIENTAS.md).

Dos tipos, con el mismo encabezado (descripcion, frases de voz y respuesta):
- http: Atentina llama a una API. El pedido se separa en path, query, headers y body, y cada parametro
  tiene un solo origen: lo llena el modelo (tiene `description` y no `value`) o es fijo (`value`, que
  puede ser un template). El modelo solo ve los que llena. Es el formato de ElevenLabs (webhook tool).
- code: una funcion `export default async function ({ args, secrets, call, vars })` en JavaScript,
  que corre en el sandbox (tools-runner). `parameters` es el JSON Schema de args.

Templates en los valores fijos: {{x}} (una variable de la conversacion, app/conversation/variables.py),
{{secrets.NOMBRE}}, {{call.id|channel|mode|direction|from|to|phone|summary}}, {{agent.slug|version}}, {{channel}},
{{now}}, {{today}} y {{fields.x}}. {{call.messages}} va sola, como valor completo de un campo del body JSON
(post-call). El host de la URL nunca lleva templates (SSRF).
"""
import re
from typing import Any, Literal
from urllib.parse import urlparse

import jsonschema
from pydantic import BaseModel, Field, TypeAdapter, ValidationError, field_validator, model_validator

from ..llm import platform_tools

SLUG_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
SECRET_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
HEADER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-_]{0,63}$")
PARAM_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_\-]{0,63}$")
TEMPLATE_RE = re.compile(r"\{\{\s*([a-z][a-z0-9_]*)(?:\.([A-Za-z0-9_]+))?\s*\}\}")
# {variable} de la ruta, sin confundirla con un template {{...}}.
PATH_VAR_RE = re.compile(r"(?<!\{)\{([A-Za-z_][A-Za-z0-9_]*)\}(?!\})")
HOST_RE = re.compile(r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+(:\d{1,5})?$")

# Los nombres de las herramientas de la plataforma (las que no se ejecutan y search_knowledge): el cliente no
# los puede usar. Sale de platform_tools para no copiar la lista.
RESERVED = set(platform_tools.NAMES) | {platform_tools.SEARCH_KNOWLEDGE}
CALL_KEYS = {"id", "channel", "mode", "direction", "from", "to", "phone", "summary", "messages"}
MESSAGES_TEMPLATE_RE = re.compile(r"\{\{\s*call\.messages\s*\}\}")
MESSAGES_SOLO = "{{call.messages}} va sola, como valor completo de un campo del body JSON"
AGENT_KEYS = {"slug", "version"}
# Con nombre ({{ns.x}}) y sin nombre; cualquier otro {{x}} es una variable de la conversacion.
NAMESPACES = {"secrets", "call", "agent", "fields"}
BARE = {"now", "today", "channel"}
# Los espacios que reemplazo {{x}}: se rechazan para que no queden vacios sin aviso.
OLD_NAMESPACES = {"contact", "vars"}
# Headers que arma el cliente HTTP o la plataforma.
FORBIDDEN_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "user-agent",
                     "idempotency-key", "x-atentina-signature", "x-atentina-conversation-id", "x-atentina-tool"}
SCALARS = ("string", "integer", "number", "boolean")
MAX_CODE_CHARS = 50_000
MAX_SECRET_CHARS = 10_000
# Rutas con puntos e indices, como las de response.pick y las relativas de media.
PATH_RE = re.compile(r"[A-Za-z0-9_\-]+(\[\d+\])*(\.[A-Za-z0-9_\-]+(\[\d+\])*)*")


def templates(text: str) -> list[tuple[str, str | None]]:
    return [(m.group(1), m.group(2)) for m in TEMPLATE_RE.finditer(text)]


def is_messages_template(value: Any) -> bool:
    """True si el valor es exactamente {{call.messages}} (con espacios dentro de las llaves)."""
    return isinstance(value, str) and MESSAGES_TEMPLATE_RE.fullmatch(value) is not None


def _valid() -> str:
    """Las variables validas, del catalogo (GET /variables/catalog), para el mensaje de error."""
    from ..conversation.variables import SYSTEM_VARIABLES
    names = [v["name"] for v in SYSTEM_VARIABLES if "tool" in v["applies_to"]]
    return "{{nombre}} de una variable, " + ", ".join(f"{{{{{n}}}}}" for n in names)


def check_template(text: str, where: str) -> None:
    from ..conversation.variables import name_error
    for ns, key in templates(text):
        if ns in OLD_NAMESPACES and key is not None:
            raise ValueError(f"{where}: {{{{{ns}.{key}}}}} ya no existe: usá {{{{{key}}}}}")
        if ns in BARE:
            if key is not None:
                raise ValueError(f"{where}: {{{{{ns}}}}} va sin punto")
            continue
        if ns not in NAMESPACES:
            if key is not None:
                raise ValueError(f"{where}: variable desconocida {{{{{ns}.{key}}}}} (valen {_valid()})")
            if msg := name_error(ns):
                raise ValueError(f"{where}: {{{{{ns}}}}}: {msg}")
            continue
        if key is None:
            raise ValueError(f"{where}: {{{{{ns}}}}} necesita un nombre ({{{{{ns}.nombre}}}})")
        if ns == "secrets" and not SECRET_RE.fullmatch(key):
            raise ValueError(f"{where}: secreto {key!r}: mayúsculas, números y _ (ej. CRM_TOKEN)")
        if ns == "call" and key == "messages":
            raise ValueError(f"{where}: {MESSAGES_SOLO}")
        if ns == "call" and key not in CALL_KEYS:
            raise ValueError(f"{where}: {{{{call.{key}}}}} no existe ({', '.join(sorted(CALL_KEYS))})")
        if ns == "agent" and key not in AGENT_KEYS:
            raise ValueError(f"{where}: {{{{agent.{key}}}}} no existe (slug, version)")


def secrets_in(text: str) -> set[str]:
    return {key for ns, key in templates(text) if ns == "secrets" and key}


class Param(BaseModel):
    """Un parametro de path o query (escalar; en query tambien un array de escalares)."""
    model_config = {"extra": "forbid"}
    type: Literal["string", "integer", "number", "boolean", "array"] = "string"
    description: str | None = Field(default=None, max_length=500)
    enum: list[str | int | float] | None = None
    format: str | None = Field(default=None, max_length=32)
    items: dict[str, Any] | None = None
    # Fijo: literal o template. Con value el modelo no lo ve.
    value: str | int | float | bool | list[str | int | float | bool] | None = None
    required: bool = False

    @property
    def by_llm(self) -> bool:
        return self.value is None

    def llm_schema(self) -> dict:
        out: dict[str, Any] = {"type": self.type}
        if self.description:
            out["description"] = self.description
        if self.enum:
            out["enum"] = self.enum
        if self.format:
            out["format"] = self.format
        if self.type == "array":
            out["items"] = self.items or {"type": "string"}
        return out


class Delayed(BaseModel):
    model_config = {"extra": "forbid"}
    after_ms: int = Field(default=3000, ge=500, le=30000)
    text: str = Field(min_length=1, max_length=200)


class Messages(BaseModel):
    """Frases de voz: al empezar, si tarda y si falla."""
    model_config = {"extra": "forbid"}
    start: str | None = Field(default=None, max_length=200)
    delayed: Delayed | None = None
    failed: str | None = Field(default=None, max_length=200)


class ResponseConfig(BaseModel):
    model_config = {"extra": "forbid"}
    # Rutas con puntos y [i] que se quedan del resultado (vacio = todo).
    pick: list[str] = Field(default_factory=list, max_length=30)
    max_chars: int = Field(default=4000, ge=200, le=15000)

    @field_validator("pick")
    @classmethod
    def _paths(cls, value: list[str]) -> list[str]:
        for p in value:
            if not PATH_RE.fullmatch(p):
                raise ValueError(f"response.pick: ruta invalida {p!r} (ej. data.items[0].nombre)")
        return value


class MediaConfig(BaseModel):
    """Imagenes y videos que devuelve el resultado: rutas en los datos (items, url, type y caption relativas a
    cada item) para extraerlos y descargarlos al turno (docs/features/HERRAMIENTAS.md)."""
    model_config = {"extra": "forbid"}
    items: str = Field(min_length=1, max_length=200)
    url: str = Field(min_length=1, max_length=200)
    type: str | None = Field(default=None, min_length=1, max_length=200)
    caption: str | None = Field(default=None, min_length=1, max_length=200)
    max: int = Field(default=5, ge=1, le=5)

    @field_validator("items", "url", "type", "caption")
    @classmethod
    def _paths(cls, value: str | None) -> str | None:
        if value is not None and not PATH_RE.fullmatch(value):
            raise ValueError(f"media: ruta invalida {value!r} (ej. fotos[0].archivo.url)")
        return value


class Assign(BaseModel):
    """Guarda un valor del resultado en una variable de la conversacion ({{x}}), para el resto de la conversacion
    y las herramientas siguientes."""
    model_config = {"extra": "forbid"}
    var: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    path: str = Field(min_length=1, max_length=200)
    # Va a las herramientas, nunca al modelo (prompt, analisis, derivacion, headers del agente externo).
    hide: bool = False

    @field_validator("var")
    @classmethod
    def _not_reserved(cls, value: str) -> str:
        from ..conversation.variables import name_error
        if msg := name_error(value):
            raise ValueError(f"assign.var: {msg}")
        return value


AUTH_TYPES = ("bearer", "api_key", "basic", "oauth2_client_credentials")


class Auth(BaseModel):
    """La autenticacion de una herramienta HTTP: ninguna, una credencial del cliente (`credential`, la que arma la
    UI) o configurada en la herramienta. Una credencial guarda un Auth de los otros tipos (Credential)."""
    type: Literal["none", "credential", "bearer", "api_key", "basic", "oauth2_client_credentials"] = "none"
    credential: str | None = None      # credential: slug de la credencial del cliente
    # El secreto (del cliente o del agente) que se usa: token, key, clave o client secret.
    secret: str | None = None
    header: str | None = None          # bearer y api_key en header
    prefix: str | None = None          # bearer: "Bearer " por default
    name: str | None = None            # api_key: nombre del header o del parametro
    in_: Literal["header", "query"] | None = Field(default=None, alias="in")
    username: str | None = None        # basic (literal o template)
    token_url: str | None = None       # oauth2
    client_id: str | None = None
    scope: str | None = None
    audience: str | None = None
    client_auth: Literal["body", "basic"] = "body"

    model_config = {"extra": "forbid", "populate_by_name": True}

    @model_validator(mode="after")
    def _consistent(self) -> "Auth":
        if self.type == "none":
            return self
        if self.type == "credential":
            if not self.credential or not SLUG_RE.fullmatch(self.credential):
                raise ValueError("auth.credential: el slug de una credencial del cliente (ej. api_crm)")
            if self.model_dump(exclude={"type", "credential", "client_auth"}, exclude_none=True):
                raise ValueError("auth: con una credencial va solo su slug (el resto está en la credencial)")
            return self
        if self.credential:
            raise ValueError("auth.credential: solo con type credential")
        if not self.secret or not SECRET_RE.fullmatch(self.secret):
            raise ValueError("auth.secret: el nombre del secreto (ej. CRM_TOKEN)")
        if self.type == "api_key":
            if not self.name or not (HEADER_RE.fullmatch(self.name) if (self.in_ or "header") == "header"
                                     else PARAM_RE.fullmatch(self.name)):
                raise ValueError("auth.name: el nombre del header o del parametro de la key (ej. X-API-Key)")
            if (self.in_ or "header") == "header" and self.name.lower() in FORBIDDEN_HEADERS:
                raise ValueError(f"auth.name: {self.name} lo pone la plataforma")
        if self.type == "bearer" and self.header and (not HEADER_RE.fullmatch(self.header)
                                                      or self.header.lower() in FORBIDDEN_HEADERS):
            raise ValueError("auth.header: nombre de header invalido")
        if self.type == "basic":
            if not self.username:
                raise ValueError("auth.username: obligatorio con basic")
            check_template(self.username, "auth.username")
        if self.type == "oauth2_client_credentials":
            if not self.token_url or not self.client_id:
                raise ValueError("auth: token_url y client_id son obligatorios con oauth2_client_credentials")
            check_url(self.token_url, "auth.token_url", allow_templates=False)
            check_template(self.client_id, "auth.client_id")
        return self

    def header_name(self) -> str | None:
        if self.type == "bearer":
            return self.header or "Authorization"
        if self.type == "api_key" and (self.in_ or "header") == "header":
            return self.name
        if self.type in ("basic", "oauth2_client_credentials"):
            return "Authorization"
        return None

    def secret_names(self) -> set[str]:
        out = {self.secret} if self.type != "none" and self.secret else set()
        for text in (self.username, self.client_id):
            if text:
                out |= secrets_in(text)
        return out


def credential_auth(data: dict) -> Auth:
    """El Auth de una credencial: uno de AUTH_TYPES (ValueError si no)."""
    auth = Auth.model_validate(data)
    if auth.type not in AUTH_TYPES:
        raise ValueError("auth.type: bearer, api_key, basic o oauth2_client_credentials")
    return auth


def resolve(tool: "HttpTool | CodeTool", credentials: dict[str, Auth]) -> "HttpTool | CodeTool":
    """La herramienta con la credencial reemplazada por su Auth. Si la credencial no existe queda como esta: la
    ejecucion falla con missing_credential."""
    if not isinstance(tool, HttpTool) or tool.http.auth.type != "credential":
        return tool
    auth = credentials.get(tool.http.auth.credential or "")
    if auth is None:
        return tool
    return tool.model_copy(update={"http": tool.http.model_copy(update={"auth": auth})})


def credential_of(tool: "HttpTool | CodeTool") -> str | None:
    if isinstance(tool, HttpTool) and tool.http.auth.type == "credential":
        return tool.http.auth.credential
    return None


def check_url(url: str, where: str, *, allow_templates: bool = True) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"{where}: tiene que ser una URL http(s) completa")
    if parsed.username or parsed.password:
        raise ValueError(f"{where}: sin usuario ni clave en la URL (usá auth)")
    if "{{" in (parsed.hostname or "") or "{" in (parsed.netloc or ""):
        raise ValueError(f"{where}: el host no puede tener variables")
    if not allow_templates and "{{" in url:
        raise ValueError(f"{where}: sin variables")
    if parsed.fragment:
        raise ValueError(f"{where}: sin #fragmento")


# La frase que sumaba `confirm: true` (deprecado): solo para aceptar definiciones viejas; se borra en el proximo
# ciclo, junto con _without_confirm. La migracion 0075 tiene su propia copia.
CONFIRM_NOTE = "Antes de usarla, confirmá con la persona lo que vas a hacer."
_BOOL = TypeAdapter(bool)


class ToolBase(BaseModel):
    """Lo comun a los dos tipos. El slug va aparte (columna de la tabla), igual que el tipo."""
    description: str = Field(min_length=1, max_length=1000,
                             description="Para el modelo: qué hace y cuándo usarla")
    messages: Messages = Field(default_factory=Messages)
    response: ResponseConfig = Field(default_factory=ResponseConfig)
    assign: list[Assign] = Field(default_factory=list, max_length=10)
    media: MediaConfig | None = None

    @model_validator(mode="before")
    @classmethod
    def _without_confirm(cls, data: Any) -> Any:
        """`confirm` se acepta un ciclo mas (definiciones viejas por la API o el MCP): se quita y, con true, la
        frase pasa a la descripcion, igual que la migracion 0075. Se borra en el proximo ciclo."""
        if not isinstance(data, dict) or "confirm" not in data:
            return data
        data = dict(data)
        try:
            confirm = _BOOL.validate_python(data.pop("confirm"))
        except ValidationError:
            raise ValueError("confirm: true o false (deprecado: escribí el pedido de confirmación en la descripción)") \
                from None
        if confirm and isinstance(data.get("description"), str):
            description = data["description"].strip()
            if not description.endswith(CONFIRM_NOTE):
                description = f"{description} {CONFIRM_NOTE}".strip()
                if len(description) > 1000:
                    raise ValueError("description: Con la frase de confirmación (confirm está deprecado), la "
                                     "descripción pasa de 1.000 caracteres: acortala o escribí el pedido de "
                                     "confirmación en la descripción.")
            data["description"] = description
        return data


class HttpConfig(BaseModel):
    model_config = {"extra": "forbid"}
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: str = Field(min_length=8, max_length=2000)
    path: dict[str, Param] = Field(default_factory=dict)
    query: dict[str, Param] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    # JSON Schema de tipo object; una propiedad de primer nivel con "value" es fija.
    body: dict[str, Any] | None = None
    content_type: Literal["application/json", "application/x-www-form-urlencoded"] = "application/json"
    auth: Auth = Field(default_factory=Auth)
    timeout_ms: int = Field(default=8000, ge=500, le=30000)
    retries: int = Field(default=0, ge=0, le=2)
    # Firma HMAC-SHA256 (X-Atentina-Signature) con el secreto ATENTINA_SIGNING_SECRET del agente.
    sign: bool = False

    @model_validator(mode="after")
    def _consistent(self) -> "HttpConfig":
        check_url(self.url, "http.url")
        check_template(PATH_VAR_RE.sub("", self.url), "http.url")
        url_vars = set(PATH_VAR_RE.findall(urlparse(self.url).path))
        if url_vars != set(self.path):
            missing, extra = url_vars - set(self.path), set(self.path) - url_vars
            parts = ([f"faltan en path: {', '.join(sorted(missing))}"] if missing else []) + \
                    ([f"no están en la URL: {', '.join(sorted(extra))}"] if extra else [])
            raise ValueError("http.path: las {variables} de la URL y path tienen que coincidir (" + "; ".join(parts) + ")")
        for where, params in (("path", self.path), ("query", self.query)):
            for name, p in params.items():
                if not PARAM_RE.fullmatch(name):
                    raise ValueError(f"http.{where}.{name}: nombre invalido")
                if where == "path" and p.type == "array":
                    raise ValueError(f"http.path.{name}: un parametro de la ruta no puede ser un array")
                _check_param(p, f"http.{where}.{name}")
        for name, value in self.headers.items():
            if not HEADER_RE.fullmatch(name):
                raise ValueError(f"http.headers.{name}: nombre de header invalido")
            if name.lower() in FORBIDDEN_HEADERS:
                raise ValueError(f"http.headers.{name}: lo pone la plataforma")
            check_template(value, f"http.headers.{name}")
            fixed = TEMPLATE_RE.sub("", value)
            if not fixed.isascii() or re.search(r"[\x00-\x1f\x7f]", fixed):
                raise ValueError(f"http.headers.{name}: un header no lleva tildes, ñ ni saltos de línea (mandá ese dato "
                                 "en la query o en el cuerpo)")
        if (auth_header := self.auth.header_name()) and auth_header.lower() in {h.lower() for h in self.headers}:
            raise ValueError(f"http.headers.{auth_header}: ya lo pone auth")
        if self.body is not None:
            if self.method in ("GET", "DELETE"):
                raise ValueError(f"http.body: {self.method} va sin body (usá query)")
            _check_body(self.body, self.content_type)
            if self.content_type == "application/x-www-form-urlencoded":
                for name, prop in (self.body.get("properties") or {}).items():
                    if prop.get("type") in ("object", "array"):
                        raise ValueError(f"http.body.{name}: un formulario solo lleva valores simples")
        names = [n for n, p in {**self.path, **self.query}.items() if p.by_llm] + body_llm_names(self.body)
        if dup := {n for n in names if names.count(n) > 1}:
            raise ValueError(f"http: parametros repetidos entre path, query y body: {', '.join(sorted(dup))}")
        return self


def _check_param(p: Param, where: str) -> None:
    if p.value is None:
        if not p.description:
            raise ValueError(f"{where}: lleva description (lo completa el agente) o value (fijo)")
        return
    values = p.value if isinstance(p.value, list) else [p.value]
    for v in values:
        if isinstance(v, str):
            check_template(v, where)


def _check_body(body: dict, content_type: str = "application/json") -> None:
    if body.get("type", "object") != "object":
        raise ValueError("http.body: tiene que ser un JSON Schema de tipo object")
    props = body.get("properties")
    if not isinstance(props, dict):
        raise ValueError("http.body.properties: obligatorio")
    for name, prop in props.items():
        if not isinstance(prop, dict):
            raise ValueError(f"http.body.{name}: tiene que ser un objeto")
        if "value" in prop:
            value = prop["value"]
            values = value if isinstance(value, list) else [value]
            for v in values:
                if isinstance(v, str):
                    if is_messages_template(v):
                        # Solo el valor entero en un body JSON, sin declarar otro tipo que array.
                        if (isinstance(value, list) or content_type != "application/json"
                                or prop.get("type") not in (None, "array")):
                            raise ValueError(f"http.body.{name}: {MESSAGES_SOLO}")
                        continue
                    check_template(v, f"http.body.{name}")
        elif not prop.get("description") and prop.get("type") != "object":
            raise ValueError(f"http.body.{name}: lleva description (lo completa el agente) o value (fijo)")
    try:
        jsonschema.Draft202012Validator.check_schema(llm_body_schema(body) or {"type": "object"})
    except jsonschema.SchemaError as e:
        raise ValueError(f"http.body: JSON Schema invalido: {e.message}") from None


def llm_body_schema(body: dict | None) -> dict | None:
    """El body sin las propiedades fijas: lo que completa el modelo."""
    if not body:
        return None
    props = {k: v for k, v in (body.get("properties") or {}).items() if "value" not in v}
    if not props:
        return None
    required = [r for r in body.get("required") or [] if r in props]
    return {"type": "object", "properties": props, **({"required": required} if required else {})}


def body_llm_names(body: dict | None) -> list[str]:
    schema = llm_body_schema(body)
    return list(schema["properties"]) if schema else []


def _body_secrets(body: dict | None) -> set[str]:
    out: set[str] = set()
    for prop in (body or {}).get("properties", {}).values():
        values = prop.get("value") if isinstance(prop, dict) else None
        for v in values if isinstance(values, list) else [values]:
            if isinstance(v, str):
                out |= secrets_in(v)
    return out


class HttpTool(ToolBase):
    model_config = {"extra": "forbid"}
    http: HttpConfig


class CodeTool(ToolBase):
    model_config = {"extra": "forbid"}
    parameters: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    code: str = Field(min_length=20, max_length=MAX_CODE_CHARS)
    secrets: list[str] = Field(default_factory=list, max_length=20)
    allowed_hosts: list[str] = Field(default_factory=list, max_length=20)
    timeout_ms: int = Field(default=5000, ge=500, le=30000)

    @model_validator(mode="after")
    def _consistent(self) -> "CodeTool":
        if self.parameters.get("type", "object") != "object" or not isinstance(self.parameters.get("properties", {}), dict):
            raise ValueError("parameters: tiene que ser un JSON Schema de tipo object")
        try:
            jsonschema.Draft202012Validator.check_schema(self.parameters)
        except jsonschema.SchemaError as e:
            raise ValueError(f"parameters: JSON Schema invalido: {e.message}") from None
        for name in self.secrets:
            if not SECRET_RE.fullmatch(name):
                raise ValueError(f"secrets: {name!r}: mayúsculas, números y _ (ej. CRM_TOKEN)")
        self.allowed_hosts = [h.strip().lower() for h in self.allowed_hosts]
        for host in self.allowed_hosts:
            if not HOST_RE.fullmatch(host):
                raise ValueError(f"allowed_hosts: {host!r}: un dominio, con puerto si no es el 443, sin https:// ni ruta "
                                 "(ej. api.ejemplo.com)")
        if not re.search(r"export\s+default", self.code):
            raise ValueError("code: el módulo necesita un export default async function")
        return self


ToolType = Literal["http", "code"]


def parse(tool_type: str, definition: dict) -> HttpTool | CodeTool:
    """La definicion validada; ValueError (de pydantic) si no vale."""
    if tool_type == "http":
        return HttpTool.model_validate(definition)
    if tool_type == "code":
        return CodeTool.model_validate(definition)
    raise ValueError("type: http o code")


def check_slug(slug: str) -> str:
    if not SLUG_RE.fullmatch(slug):
        raise ValueError("slug: minúsculas, números y _ (ej. consultar_turnos), de 2 a 64")
    if slug in RESERVED:
        raise ValueError(f"slug: {slug} es de la plataforma")
    return slug


def required_secrets(tool: HttpTool | CodeTool) -> set[str]:
    """Los secretos que usa la herramienta (del cliente o del agente). Con una credencial, despues de resolve."""
    if isinstance(tool, CodeTool):
        return set(tool.secrets)
    h = tool.http
    out = secrets_in(h.url) | h.auth.secret_names() | _body_secrets(h.body)
    for value in h.headers.values():
        out |= secrets_in(value)
    for p in [*h.path.values(), *h.query.values()]:
        for v in p.value if isinstance(p.value, list) else [p.value]:
            if isinstance(v, str):
                out |= secrets_in(v)
    if h.sign:
        out.add(SIGNING_SECRET)
    return out


SIGNING_SECRET = "ATENTINA_SIGNING_SECRET"


def llm_parameters(tool: HttpTool | CodeTool) -> dict:
    """El JSON Schema de los argumentos que completa el modelo."""
    if isinstance(tool, CodeTool):
        return {"type": "object", **tool.parameters, "properties": tool.parameters.get("properties", {})}
    h = tool.http
    props: dict[str, Any] = {}
    required: list[str] = []
    for name, p in h.path.items():
        if p.by_llm:
            props[name] = p.llm_schema()
            required.append(name)
    for name, p in h.query.items():
        if p.by_llm:
            props[name] = p.llm_schema()
            if p.required:
                required.append(name)
    if body := llm_body_schema(h.body):
        props.update(body["properties"])
        required += body.get("required", [])
    return {"type": "object", "properties": props, **({"required": required} if required else {})}


# Protocolo del resultado (lo que devuelve runtime.finish), al final de cada descripcion.
RESULT_NOTE = 'Devuelve {"ok": true, "data": ...} o {"ok": false, "error": ...}.'
MEDIA_NOTE = ('Si el resultado trae "media", son imágenes o videos que se envían con tu respuesta: cada uno tiene '
              '"id", "tipo", "descripcion" y "estado". No inventes ni escribas URLs.')


MEDIA_CHANNELS = ("whatsapp", "webchat")


def channel_shows_media(channel: str | None) -> bool:
    """Los canales que muestran las imagenes y videos que devuelven las herramientas."""
    return channel in MEDIA_CHANNELS


def openai_tool(slug: str, tool: HttpTool | CodeTool, *, shows_media: bool = True) -> dict:
    """Formato de function calling de OpenAI (chat completions), el que hablan todos los proveedores.
    shows_media: si el canal muestra imagenes y videos; en voz la descripcion va sin MEDIA_NOTE."""
    description = " ".join(p for p in (tool.description.strip(), RESULT_NOTE,
                                       MEDIA_NOTE if tool.media and shows_media else "") if p)
    return {"type": "function", "function": {"name": slug, "description": description,
                                             "parameters": llm_parameters(tool)}}


def validate_args(tool: HttpTool | CodeTool, args: Any) -> str | None:
    """None si los argumentos del modelo cumplen el esquema; si no, el error para devolverle."""
    if not isinstance(args, dict):
        return "los argumentos tienen que ser un objeto JSON"
    validator = jsonschema.Draft202012Validator(llm_parameters(tool))
    errors = sorted(validator.iter_errors(args), key=lambda e: list(e.path))
    if not errors:
        return None
    e = errors[0]
    where = ".".join(str(p) for p in e.path) or "argumentos"
    return f"{where}: {e.message}"

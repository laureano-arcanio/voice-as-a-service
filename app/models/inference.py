"""Catalogo de inferencia de Atentina (docs/features/LLM_CONEXIONES.md, "Modelos de Atentina").

`inference_servers` es un servidor compatible con la API de OpenAI (`openai_compatible`) o OpenRouter;
`inference_models`, un modelo servido por el, con su tipo (`chat` o `embedding`), su dialecto y su
generacion por defecto. Uno de cada tipo es el default de la plataforma (`is_default`, indice unico
parcial por `task`) y el de chat es el respaldo de todos los agentes.
`inference_server_clients`: los clientes habilitados en un servidor restringido, con su key propia opcional.

Las keys se guardan cifradas (Fernet con `WA_TOKEN_KEY`). En un servidor, NULL es la clave interna del .env
(`VLLM_API_KEY`); en una fila de cliente, NULL es la key global del servidor. Nunca salen enteras: solo `last4`.
"""
import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base, JSONDoc
from ._common import IdMixin, TimestampMixin


class InferenceServer(IdMixin, TimestampMixin, Base):
    __tablename__ = "inference_servers"

    name: Mapped[str] = mapped_column(String(64))
    # openai_compatible | openrouter
    kind: Mapped[str] = mapped_column(String(24))
    base_url: Mapped[str] = mapped_column(String(255))
    # NULL: la clave interna de la plataforma (VLLM_API_KEY).
    api_key_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    last4: Mapped[str] = mapped_column(String(8), default="")
    # Header X-Atentina-Conversation-Id (balanceador del servidor propio).
    affinity: Mapped[bool] = mapped_column(Boolean, default=False)
    retries: Mapped[int] = mapped_column(Integer, default=0)
    timeout: Mapped[float] = mapped_column(Float, default=30.0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    @property
    def has_key(self) -> bool:
        """Si el servidor tiene una key propia; sin ella usa la interna del .env."""
        return self.api_key_enc is not None


class InferenceModel(IdMixin, TimestampMixin, Base):
    __tablename__ = "inference_models"
    __table_args__ = (
        # Un solo default de la plataforma por tipo (0080): uno de chat y uno de embeddings.
        Index("uq_inference_models_default", "task", unique=True,
              postgresql_where=text("is_default"), sqlite_where=text("is_default")),
        CheckConstraint("task IN ('chat', 'embedding')", name="ck_inference_models_task"),
        CheckConstraint("length(query_prefix) <= 500", name="ck_inference_models_query_prefix"),
    )

    # Inmutable: es lo que guarda la definicion del agente.
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    label: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    server_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("inference_servers.id", ondelete="CASCADE"), index=True)
    # El id del modelo en el servidor (VLLM_LLM_MODEL, el slug de OpenRouter).
    model: Mapped[str] = mapped_column(String(128))
    # chat (conversacion) | embedding (base de conocimiento). Inmutable.
    task: Mapped[str] = mapped_column(String(10), default="chat", server_default="chat")
    # Enrutado a proveedores de OpenRouter (solo un servidor openrouter; app/llm/openrouter.py).
    provider: Mapped[dict | None] = mapped_column(JSONDoc, nullable=True)
    # template | effort | none (app/llm/spec.py).
    reasoning: Mapped[str] = mapped_column(String(16), default="none")
    # Los parametros que acepta el servidor (app/llm/params.py); los demas se descartan del pedido.
    params: Mapped[list] = mapped_column(JSONDoc, default=list)
    defaults: Mapped[dict] = mapped_column(JSONDoc, default=dict)
    thinking_defaults: Mapped[dict] = mapped_column(JSONDoc, default=dict)
    # Prefijo que se antepone solo a la consulta (embeddings; Qwen3-Embedding lo pide), hasta 500.
    query_prefix: Mapped[str] = mapped_column(Text, default="", server_default="")
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_test_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_test_detail: Mapped[str] = mapped_column(String(255), default="")


class InferenceServerClient(TimestampMixin, Base):
    """Un cliente habilitado en un servidor restringido. Sin fila, el cliente no usa los modelos de ese servidor;
    con fila, usa la key global del servidor o la suya (`api_key_enc`, cifrada)."""

    __tablename__ = "inference_server_clients"

    server_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("inference_servers.id", ondelete="CASCADE"), primary_key=True)
    client_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    # NULL: la key global del servidor.
    api_key_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    last4: Mapped[str] = mapped_column(String(8), default="")
    created_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    @property
    def has_own_key(self) -> bool:
        """Si el cliente usa su propia key; sin ella, la global del servidor."""
        return self.api_key_enc is not None

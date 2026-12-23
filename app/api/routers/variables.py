"""Catalogo de variables dinamicas (app/conversation/variables.py): el mismo para todos los clientes."""
from fastapi import APIRouter

from ...conversation import suggested, variables
from ...llm import protocol
from ...llm.prompt import DEFAULT_ANALYSIS_PROMPT
from ..deps import CurrentPrincipal
from ..schemas import VariableCatalogOut

router = APIRouter(tags=["variables"])


@router.get("/variables/catalog", response_model=VariableCatalogOut)
def variable_catalog(_: CurrentPrincipal):
    """Reglas de nombres de las variables de usuario, topes y las variables del sistema con donde se pueden usar
    (`applies_to`: prompt, first_message, analysis, handoff, tool). Sin datos del cliente. `defaults` trae los
    textos de la plataforma: el del análisis y los sugeridos de la definición (app/conversation/suggested.py);
    `protocol`, los textos fijos que recibe el modelo (app/llm/protocol.py)."""
    return {**variables.catalog(), "defaults": {
        "analysis_prompt": DEFAULT_ANALYSIS_PROMPT,
        "channel_instructions": suggested.CHANNEL_INSTRUCTIONS,
        "summary_instructions": suggested.SUMMARY_INSTRUCTIONS,
        "handoff_summary_prompt": suggested.HANDOFF_SUMMARY_PROMPT,
        "repeat_when": suggested.REPEAT_WHEN,
        "knowledge_when": suggested.KNOWLEDGE_WHEN,
        "knowledge_media_when": suggested.KNOWLEDGE_MEDIA_WHEN,
        "gaps_instructions": suggested.GAPS_INSTRUCTIONS,
    }, "protocol": protocol.entries()}

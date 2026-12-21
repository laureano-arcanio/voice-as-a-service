"""Protocolo de la plataforma a la vista: los textos fijos que recibe el modelo ademas de la definicion del agente
y de las herramientas (esas salen de app/llm/platform_tools.py, `offered`). Cada entrada se arma desde la
constante o la funcion que usa el motor, sin copiar el texto: lo que se muestra es lo que se manda. Lo muestra
"Lo que recibe el modelo" (GET /variables/catalog -> protocol); es el mismo para todos los clientes."""
from ..conversation.models import WEB_CHAT_CHANNEL
from ..services.handoff import SUMMARY_FORMAT
from ..tools import media as tool_media
from ..tools.conversation import not_found
from ..tools.schema import MEDIA_NOTE, RESULT_NOTE
from ..voice import dtmf
from .anthropic_client import OPENING
from .prompt import (
    EXTRACTION_REQUEST,
    EXTRACTION_VARIABLES,
    TRUNCATED,
    VOICE_NOTE_TAG,
    handoff_result,
)

ALL = ["voice", "whatsapp", WEB_CHAT_CHANNEL]


def entries() -> list[dict]:
    """[{key, label, text, channels}]: `channels`, los canales en que el modelo puede recibir ese texto."""
    request = EXTRACTION_REQUEST.format(
        agent="<nombre del agente>", fields="<campos del análisis en YAML>\n",
        variables=EXTRACTION_VARIABLES.format(variables="<variables visibles en JSON, si hay>"),
        conversation="<la conversación, un mensaje por línea>", known="<datos ya guardados en JSON>")
    return [
        {"key": "voice_note_tag", "label": "Marca de los audios de la persona (va antes del texto transcripto)",
         "text": VOICE_NOTE_TAG, "channels": ["whatsapp"]},
        {"key": "dtmf", "label": "Teclas que marcó quien llama (un turno de la persona)",
         "text": dtmf.text("<teclas>"), "channels": ["voice"]},
        {"key": "anthropic_opening", "label": "Primer mensaje de la persona con un modelo de Anthropic, si la "
                                              "conversación empieza con el agente",
         "text": OPENING, "channels": ALL},
        {"key": "tool_result_note", "label": "Final de la descripción de cada herramienta del cliente",
         "text": RESULT_NOTE, "channels": ALL},
        {"key": "media_note", "label": "Final de la descripción de una herramienta que devuelve imágenes y videos",
         "text": MEDIA_NOTE, "channels": ["whatsapp", WEB_CHAT_CHANNEL]},
        {"key": "media_sent", "label": "Estado de un medio que se envía con la respuesta",
         "text": tool_media.STATE_SENT, "channels": ["whatsapp", WEB_CHAT_CHANNEL]},
        {"key": "media_channel", "label": "Estado de un medio en un canal que no muestra imágenes ni videos",
         "text": tool_media.STATE_CHANNEL, "channels": ["voice"]},
        {"key": "media_failed",
         "label": "Estado de un medio que no se pudo obtener (motivos: " + ", ".join(tool_media.REASONS) + ")",
         "text": tool_media.failed("<motivo>"), "channels": ["whatsapp", WEB_CHAT_CHANNEL]},
        {"key": "tool_not_found", "label": "Resultado de una herramienta del cliente que el turno no tiene",
         "text": not_found("<nombre>"), "channels": ALL},
        {"key": "truncated", "label": "Marca de recorte de los argumentos y el resultado de una herramienta en el "
                                      "historial", "text": TRUNCATED, "channels": ALL},
        {"key": "handoff_result", "label": "Resultado de transfer_call en el historial",
         "text": handoff_result("<área>"), "channels": ["voice", "whatsapp"]},
        {"key": "handoff_summary_format", "label": "Se suma al pedido del resumen para la persona del equipo "
                                                   "(handoff.summary_prompt)",
         "text": SUMMARY_FORMAT, "channels": ["voice", "whatsapp"]},
        {"key": "analysis_request", "label": "Pedido del análisis (mensaje al extractor, después de su prompt)",
         "text": request, "channels": ALL},
    ]

"""Textos de comportamiento de la definicion (app/conversation/suggested.py): channels, analysis.summary_instructions,
handoff.summary_prompt y turn_attention.repeat_when. Una definicion sin los campos manda lo mismo que antes de que
fueran editables, caracter por caracter; null o {} dan el sugerido y "" no agrega nada."""
import pytest

from app.conversation import suggested
from app.conversation.models import ConversationState, Workflow
from app.llm.prompt import (
    analysis_system_prompt,
    build_system_prompt,
    build_turn_messages,
)
from app.services.agents import normalize_definition

# Los textos de hoy, literales: si un sugerido cambia, una definicion guardada sin el campo cambiaria lo que
# recibe el modelo sin que nadie la edite.
FROZEN = "Los textos sugeridos estan congelados: cambiarlos necesita una migracion que escriba el texto viejo en las " \
         "definiciones guardadas sin el campo (app/conversation/suggested.py)."
VOICE = "Estás en una llamada telefónica. Tu respuesta se dice en voz alta."
WHATSAPP = ("Estás conversando por WhatsApp. Tu respuesta se manda como mensaje de texto (formato de WhatsApp: "
            "*negrita* con un asterisco, sin otro markdown) o, si la persona mandó un audio, como nota de voz. Los "
            "audios de la persona te llegan transcriptos y marcados [nota de voz transcripta]. No recibís imágenes.")
WEBCHAT = ("Estás conversando por el chat de un sitio web. Podés dar formato con Markdown (negrita, listas, tablas y "
           "enlaces); sin imágenes ni HTML.")
SUMMARY = "En summary, un resumen breve de la conversación: qué quería la persona y cómo terminó."
HANDOFF = ("Resumí la llamada para la persona del equipo que la va a atender, en una sola frase de hasta 15 palabras: "
           "quién llama (si dijo su nombre) y qué necesita.")
REPEAT = "Cuando la persona pide que repitas, dice que no escuchó o contesta con una duda"

OLD = {"id": "a", "version": 1, "agent": {"name": "Ana", "language": "es-AR"}, "prompt": "# Identidad\nSos Ana.",
       "analysis": {"summary": True}, "handoff": {"areas": []}, "turn_attention": {"enabled": True}}


def wf(**extra) -> Workflow:
    return Workflow.model_validate({**OLD, **extra})


def state(channel: str) -> ConversationState:
    return ConversationState(conversation_id="c", agent_id="a", channel=channel, fields={})


def test_suggested_texts_are_frozen():
    assert suggested.CHANNEL_INSTRUCTIONS == {"voice": VOICE, "whatsapp": WHATSAPP, "webchat": WEBCHAT}, FROZEN
    assert suggested.SUMMARY_INSTRUCTIONS == SUMMARY, FROZEN
    assert suggested.HANDOFF_SUMMARY_PROMPT == HANDOFF, FROZEN
    assert suggested.REPEAT_WHEN == REPEAT, FROZEN


def test_old_definition_sends_todays_system_prompt():
    """Sin channels: voz y WhatsApp, el system prompt completo de hoy."""
    old = wf()
    assert build_system_prompt(old, "voice", state("voice")) == \
        "Estás en una llamada telefónica. Tu respuesta se dice en voz alta.\n\n# Identidad\nSos Ana."
    assert build_system_prompt(old, "whatsapp", state("whatsapp")) == (
        "Estás conversando por WhatsApp. Tu respuesta se manda como mensaje de texto (formato de WhatsApp: *negrita* "
        "con un asterisco, sin otro markdown) o, si la persona mandó un audio, como nota de voz. Los audios de la "
        "persona te llegan transcriptos y marcados [nota de voz transcripta]. No recibís imágenes.\n\n"
        "# Identidad\nSos Ana.")
    assert build_system_prompt(old, "webchat").startswith(WEBCHAT + "\n\n")


def test_old_definition_sends_todays_analysis_prompt():
    system = analysis_system_prompt(wf(), state("voice"))
    assert system.endswith(". KNOWN FIELDS son los datos ya guardados. " + SUMMARY)


@pytest.mark.parametrize("channels", [None, {}, {"voice": None}, {"voice": {}}, {"voice": {"instructions": None}},
                                      {"whatsapp": {"instructions": "Otra"}}])
def test_null_or_empty_block_gives_the_suggested(channels):
    assert wf(channels=channels).channels.voice.instructions == VOICE


@pytest.mark.parametrize("extra, read", [
    ({"analysis": {"summary_instructions": None}}, lambda w: w.analysis.summary_instructions == SUMMARY),
    ({"handoff": {"summary_prompt": None}}, lambda w: w.handoff.summary_prompt == HANDOFF),
    ({"turn_attention": {"repeat_when": None}}, lambda w: w.turn_attention.repeat_when == REPEAT),
])
def test_null_gives_the_suggested(extra, read):
    assert read(wf(**extra))


def test_empty_channel_leaves_only_the_prompt():
    w = wf(channels={"voice": {"instructions": ""}, "whatsapp": {"instructions": "   "}})
    assert build_system_prompt(w, "voice", state("voice")) == "# Identidad\nSos Ana."
    assert build_system_prompt(w, "whatsapp", state("whatsapp")) == "# Identidad\nSos Ana."
    # Los otros canales siguen con su sugerido.
    assert build_system_prompt(w, "webchat").startswith(WEBCHAT)


def test_custom_channel_text_is_literal():
    w = wf(channels={"voice": {"instructions": "Hablás por teléfono, {{today}}."}})
    assert build_system_prompt(w, "voice", state("voice")) == "Hablás por teléfono, {{today}}.\n\n# Identidad\nSos Ana."


def test_empty_channel_and_prompt_send_no_system_message():
    w = wf(prompt="", channels={"voice": {"instructions": ""}})
    st = state("voice")
    assert build_system_prompt(w, "voice", st) == ""
    assert build_turn_messages(w, st, "Hola.") == [{"role": "user", "content": "Hola."}]
    # El system prompt fijado vacio (progress.system_prompt == "") no se vuelve a armar.
    st.progress.system_prompt = ""
    assert build_turn_messages(wf(), st, "Hola.") == [{"role": "user", "content": "Hola."}]


def test_summary_instructions_empty_or_custom():
    default = analysis_system_prompt(wf(), state("voice"))
    base = default[: -len(" " + SUMMARY)]
    assert analysis_system_prompt(wf(analysis={"summary": True, "summary_instructions": ""}), state("voice")) == base
    assert analysis_system_prompt(wf(analysis={"summary": True, "summary_instructions": " Resumí en una línea. "}),
                                  state("voice")) == base + " Resumí en una línea."
    # Sin resumen no se suma.
    assert analysis_system_prompt(wf(analysis={"summary": False}), state("voice")) == base


@pytest.mark.parametrize("path, value", [
    (("channels", "voice", "instructions"), "x" * 2001),
    (("analysis", "summary_instructions"), "x" * 2001),
    (("handoff", "summary_prompt"), "x" * 2001),
    (("turn_attention", "repeat_when"), "x" * 301),
])
def test_limits(path, value):
    data = {**OLD, "analysis": {}, "handoff": {}, "turn_attention": {}}
    node = data
    for key in path[:-1]:
        node[key] = dict(node.get(key) or {})
        node = node[key]
    node[path[-1]] = value
    with pytest.raises(ValueError, match=".".join(path)):
        Workflow.model_validate(data)


def test_saving_writes_the_texts():
    """Al normalizar (todo guardado: UI, API, MCP) los textos quedan escritos en la definicion."""
    out = normalize_definition({k: v for k, v in OLD.items() if k not in ("id", "version")}, "a", 1)
    assert out["channels"] == {"voice": {"instructions": VOICE}, "whatsapp": {"instructions": WHATSAPP},
                               "webchat": {"instructions": WEBCHAT}}
    assert out["analysis"]["summary_instructions"] == SUMMARY
    assert out["handoff"]["summary_prompt"] == HANDOFF
    assert out["turn_attention"]["repeat_when"] == REPEAT
    # Un vacio se guarda vacio (no vuelve al sugerido).
    out = normalize_definition({**OLD, "channels": {"voice": {"instructions": ""}}}, "a", 1)
    assert out["channels"]["voice"] == {"instructions": ""}

"""El motor: el LLM de conversacion decide la respuesta y el fin; la extraccion saca los
datos en segundo plano al terminar; la app valida y guarda."""
import asyncio
import json
import logging

import pytest

from app.conversation.engine import ConversationEngine, _merge_media
from app.conversation.models import AgentTurn, Extraction, Message, TurnMedia
from app.llm.prompt import classic_history

from .helpers import BASE, FakeLLM, start_with, turn_and_extract


async def test_start_conversation(store, workflow):
    engine = ConversationEngine(FakeLLM(), store)
    state, opening = engine.start_conversation("sales_discovery")
    assert opening == workflow.first_message
    assert set(state.fields) == set(workflow.analysis_fields)
    assert all(v is None for v in state.fields.values())
    assert store.get(state.conversation_id).messages[0].text == opening


async def test_start_without_opening(store):
    """WhatsApp entrante: el cliente escribe primero, sin apertura."""
    engine = ConversationEngine(FakeLLM(AgentTurn(assistant_message="¡Hola! ¿Empresa?")),
                                store)
    state, opening = engine.start_conversation("sales_discovery", channel="whatsapp", opening=False)
    assert opening == "" and state.messages == []
    saved = store.get(state.conversation_id)
    assert saved.channel == "whatsapp" and saved.messages == []
    state, _ = await engine.process_turn(state.conversation_id, "Hola, soy Juan")
    assert [m.role for m in state.messages] == ["user", "assistant"]
    assert store.get(state.conversation_id).channel == "whatsapp"


async def test_start_with_given_opening(store):
    engine = ConversationEngine(FakeLLM(), store)
    state, opening = engine.start_conversation("sales_discovery", opening="Hola Juan, te escribo por tu cuota.")
    assert opening == state.messages[0].text == "Hola Juan, te escribo por tu cuota."
    assert state.channel == "voice"


async def test_data_comes_from_the_extraction(store):
    llm = FakeLLM(AgentTurn(assistant_message="Gracias, te escribimos.", status="completed"),
                  extractions=[{"contact_name": "Juan", "company_name": "Acme", "company_activity": "Logística",
                                "employee_count": 80}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    state, turn = await turn_and_extract(engine, cid, "Soy Juan de Acme, hacemos logística y somos unas 80 personas.")
    assert turn.status == "completed"
    assert state.fields["employee_count"] == 80
    assert [m.role for m in state.messages] == ["assistant", "user", "assistant"]


async def test_the_turn_returns_before_the_extraction(store):
    """La respuesta sale sin esperar los datos; solo se extrae al terminar."""
    gate = asyncio.Event()

    class SlowExtraction(FakeLLM):
        async def extract(self, workflow, state):
            await gate.wait()
            return await super().extract(workflow, state)

    llm = SlowExtraction(AgentTurn(assistant_message="¿Empresa?"),
                         AgentTurn(assistant_message="Gracias.", status="completed"),
                         extractions=[{"contact_name": "Juan", "company_name": "Acme"}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    await engine.process_turn(cid, "Juan.")
    assert llm.extract_calls == [] and cid not in engine.extractions
    state, _ = await engine.process_turn(cid, "Acme.")
    assert state.fields["contact_name"] is None
    gate.set()
    await engine.wait_extraction(cid)
    state = store.get(cid)
    assert state.fields["contact_name"] == "Juan" and state.fields["company_name"] == "Acme"


async def test_the_llm_message_is_said_as_is(store):
    message = "Entendido, Juan. ¿Dónde trabaja el personal?"
    engine = ConversationEngine(FakeLLM(AgentTurn(assistant_message=message)), store)
    cid = start_with(engine)
    _, turn = await engine.process_turn(cid, "Hola.")
    assert turn.assistant_message == message


async def test_invented_and_invalid_fields_are_dropped_and_reported(store):
    llm = FakeLLM(AgentTurn(assistant_message="Gracias.", status="completed"),
                  extractions=[{"random_field": "foo", "employee_count": "bastantes"}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine, contact_name="Juan", company_name="Acme", company_activity="Logística")
    state, _ = await turn_and_extract(engine, cid, "Somos bastantes.")
    assert "random_field" not in state.fields and state.fields["employee_count"] is None
    assert state.progress.rejected == {"employee_count": "bastantes"}


async def test_the_llm_decides_when_it_ends(store):
    """Aunque falten datos: la app no pisa la decision (el dashboard muestra lo que falta)."""
    llm = FakeLLM(AgentTurn(assistant_message="Chau.", status="completed"),
                  extractions=[{"contact_name": "Juan"}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    state, turn = await turn_and_extract(engine, cid, "Juan, no me interesa, chau.")
    assert turn.status == "completed" and state.status == "completed"
    assert turn.assistant_message == "Chau."
    assert state.progress.outcome is None


def _row(store, cid):
    from app.models import ConversationRow

    with store.sessions() as s:
        return s.get(ConversationRow, cid)


async def test_completing_leaves_no_outcome(store):
    """El resultado es solo de plataforma: un cierre normal (aunque la extraccion encuentre datos) queda
    outcome None y conversion complete."""
    llm = FakeLLM(AgentTurn(assistant_message="Listo.", status="completed"),
                  extractions=[{"wants_demo": True, "email": "juan@acme.com"}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine, **BASE)
    state, _ = await turn_and_extract(engine, cid, "Sí, a juan arroba acme punto com.")
    assert state.fields["email"] == "juan@acme.com" and state.progress.outcome is None
    row = _row(store, cid)
    assert row.outcome is None and row.conversion == "complete"


async def test_off_topic_records_the_platform_outcome(store):
    """end_call con motivo fuera_de_tema: el unico resultado que asigna la plataforma."""
    llm = FakeLLM(AgentTurn(assistant_message="Que le vaya bien.", status="completed", end_reason="off_topic"))
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    state, _ = await turn_and_extract(engine, cid, "Me equivocué de número.")
    assert state.status == "completed" and state.progress.outcome == "fuera_de_tema"
    row = _row(store, cid)
    assert row.outcome == "fuera_de_tema" and row.conversion == "empty"


async def test_end_call_stores_the_reason_in_the_message(store):
    """El análisis ve el cierre: end_call queda en el mensaje con el motivo (terminada o fuera_de_tema)."""
    llm = FakeLLM(AgentTurn(assistant_message="Chau.", status="completed"),
                  extractions=[{}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    state, _ = await turn_and_extract(engine, cid, "gracias")
    assert state.messages[-1].end_call == "terminada"

    llm = FakeLLM(AgentTurn(assistant_message="Que le vaya bien.", status="completed", end_reason="off_topic"),
                  extractions=[{}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    state, _ = await turn_and_extract(engine, cid, "Me equivoqué.")
    assert state.messages[-1].end_call == "fuera_de_tema"

    llm = FakeLLM(AgentTurn(assistant_message="¿Empresa?"))
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    state, _ = await turn_and_extract(engine, cid, "Hola")
    assert state.messages[-1].end_call is None


async def test_extracted_email_is_stored_if_valid(store):
    """Se guarda lo que extrae el modelo, validado solo por el tipo del campo: no se revisa si el usuario lo
    dijo (eso lo mide un eval, no la plataforma)."""
    llm = FakeLLM(AgentTurn(assistant_message="Gracias.", status="completed"),
                  extractions=[{"email": "info@browix.com"}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine, **BASE, wants_demo=True)
    state, _ = await turn_and_extract(engine, cid, "Escribime a")
    assert state.fields["email"] == "info@browix.com" and state.progress.rejected == {}
    llm = FakeLLM(AgentTurn(assistant_message="Gracias.", status="completed"),
                  extractions=[{"email": "info arroba browix punto com"}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine, **BASE, wants_demo=True)
    state, _ = await turn_and_extract(engine, cid, "info arroba browix punto com")
    assert state.fields["email"] is None and state.progress.rejected == {"email": "info arroba browix punto com"}


async def test_llm_output_is_stored_per_turn(store):
    llm = FakeLLM(AgentTurn(assistant_message="Gracias.", status="completed"),
                  extractions=[{"contact_name": "Juan"}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    state, _ = await turn_and_extract(engine, cid, "Juan.")
    reply = state.messages[-1]
    assert [c["kind"] for c in reply.llm] == ["turno", "extraccion"]
    assert reply.llm[0]["input"] == "Juan." and '"contact_name": "Juan"' in reply.llm[1]["output"]


async def test_the_extraction_sees_the_whole_conversation(store):
    """La extraccion ve toda la conversacion, la despedida del agente incluida."""
    class Spy(FakeLLM):
        async def extract(self, workflow, state):
            self.seen = [m.text for m in state.messages]
            return await super().extract(workflow, state)

    llm = Spy(AgentTurn(assistant_message="Chau.", status="completed"))
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    await turn_and_extract(engine, cid, "Juan.")
    assert llm.seen[-2:] == ["Juan.", "Chau."]


async def test_retract_last_turn(store):
    llm = FakeLLM(AgentTurn(assistant_message="Gracias.", status="completed"),
                  extractions=[{"attendance_process": "sin control"}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine, contact_name="Juan")
    before = store.get(cid)
    await turn_and_extract(engine, cid, "no tenemos un control claro")
    assert engine.retract_last_turn(cid)
    after = store.get(cid)
    assert after.fields == before.fields and after.messages == before.messages
    assert not engine.retract_last_turn(cid)


async def test_retract_keeps_the_tools_of_the_undone_turn(store):
    """Un turno deshecho que ya uso una herramienta con efecto no la pierde: el turno combinado la ve en su
    respuesta y el modelo no la repite (progress.carry_tools)."""
    reserve = {"id": "call_1", "name": "reservar_turno", "arguments": '{"hora": "11:30"}', "result": '{"ok": true}'}
    other = {"id": "call_2", "name": "consultar_turnos", "arguments": "{}", "result": '{"ok": true}'}
    llm = FakeLLM(AgentTurn(assistant_message="Reservado.", tools=[reserve]),
                  AgentTurn(assistant_message="Listo, quedó reservado.", tools=[other]))
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    await engine.process_turn(cid, "reservá el de las 11:30")
    assert engine.retract_last_turn(cid)
    after = store.get(cid)
    assert after.progress.carry_tools == [reserve] and len(after.messages) == 1
    state, _ = await engine.process_turn(cid, "reservá el de las 11:30, soy Ana")
    assert state.messages[-1].tools == [reserve, other]
    assert state.progress.carry_tools == []
    # Lo ve el historial del LLM: la llamada con su id y el resultado.
    calls = [c for m in classic_history(state.messages, False) if m.get("tool_calls") for c in m["tool_calls"]]
    assert [c["id"] for c in calls] == ["call_1", "call_2"]


async def test_retract_keeps_the_media_of_the_undone_turn(store):
    """Un turno deshecho que ya guardo medios no los pierde: el turno combinado los pone en su respuesta
    (progress.carry_media), para que el canal los entregue con el texto combinado."""
    from app.conversation.models import ToolSettings
    from app.tools.conversation import TurnTools
    from app.tools.runtime import ToolContext

    llm = FakeLLM(AgentTurn(assistant_message="Te paso la foto."), AgentTurn(assistant_message="Listo."))
    engine = ConversationEngine(llm, store)
    media = iter([["m1"], ["m2"]])

    def fake_turn(workflow, state, actor):
        return TurnTools(specs=[], ctx=ToolContext(), settings=ToolSettings(), media=next(media))

    engine.tools.turn = fake_turn
    cid = start_with(engine)
    state, turn = await engine.process_turn(cid, "la foto")
    assert state.messages[-1].media == ["m1"] and turn.media == ["m1"]
    assert engine.retract_last_turn(cid)
    after = store.get(cid)
    assert after.progress.carry_media == ["m1"] and len(after.messages) == 1
    state, turn = await engine.process_turn(cid, "la foto")
    assert state.messages[-1].media == ["m1", "m2"] and turn.media == ["m1", "m2"]
    assert state.progress.carry_media == []


def test_merge_media_on_db_error_keeps_both_lists_without_dedupe(store, monkeypatch, caplog):
    """Si falla la consulta que deduplica por sha256, el turno sigue con carried + fresh sin dedupe."""
    from sqlalchemy.orm import Session

    def fail(self, *args, **kwargs):
        raise RuntimeError("base caida")

    monkeypatch.setattr(Session, "execute", fail)
    with caplog.at_level(logging.ERROR):
        out = _merge_media(store.sessions, "client", ["m1", "m2"], ["m2", "m3"])

    assert out == ["m1", "m2", "m2", "m3"]
    assert "no se pudieron combinar los medios" in caplog.text


async def test_retract_cancels_the_pending_extraction(store):
    gate = asyncio.Event()

    class SlowExtraction(FakeLLM):
        async def extract(self, workflow, state):
            await gate.wait()
            return await super().extract(workflow, state)

    llm = SlowExtraction(AgentTurn(assistant_message="Gracias.", status="completed"),
                         extractions=[{"attendance_process": "sin control"}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine, contact_name="Juan")
    await engine.process_turn(cid, "no tenemos")
    assert engine.retract_last_turn(cid)
    gate.set()
    await engine.wait_extraction(cid)
    await asyncio.sleep(0)
    assert store.get(cid).fields["attendance_process"] is None



async def test_voice_note_turn_reaches_the_llm_and_is_not_saved(store):
    """media (WhatsApp) llega al LLM en el estado del turno; se guarda que el mensaje
    del usuario fue audio, no la modalidad del turno."""
    seen = []

    class Spy(FakeLLM):
        async def converse(self, workflow, state, user_message, on_message=None):
            seen.append(state.media)
            return await super().converse(workflow, state, user_message, on_message)

    llm = Spy(AgentTurn(assistant_message="¿Empresa?"),
              AgentTurn(assistant_message="¿Rubro?"))
    engine = ConversationEngine(llm, store)
    state, _ = engine.start_conversation("sales_discovery", channel="whatsapp", opening=False)
    cid = state.conversation_id
    media = TurnMedia(user_voice_note=True, reply_voice_note=True)
    state, _ = await engine.process_turn(cid, "Soy Juan.", media=media)
    await engine.process_turn(cid, "Acme.")
    assert seen == [media, TurnMedia()]
    saved = store.get(cid)
    assert [(m.role, m.voice_note) for m in saved.messages] == [
        ("user", True), ("assistant", False), ("user", False), ("assistant", False)]
    assert saved.media == TurnMedia() and "media" not in saved.model_dump()


async def test_mark_voice_note_marks_the_last_reply(store):
    llm = FakeLLM(AgentTurn(assistant_message="¿Empresa?"))
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    await engine.process_turn(cid, "Juan.")
    assert engine.mark_voice_note(cid)
    messages = store.get(cid).messages
    assert [m.voice_note for m in messages] == [False, False, True]
    assert not engine.mark_voice_note("no-existe")


# --- Repetición de la última respuesta (repeat_last_reply, docs/features/ATENCION_TURNO.md) ---

async def test_repeat_repeats_the_last_response_without_greeting_again(store):
    """"¿cómo?" / "no te escuché": el turno repite la última respuesta tal cual, sin volver a saludar,
    y queda marcado en el mensaje del agente."""
    engine = ConversationEngine(FakeLLM(AgentTurn(assistant_message="", repeat=True)), store)
    cid = start_with(engine, last_question="¿A qué hora quiere la demo?")
    state, turn = await engine.process_turn(cid, "¿cómo?")
    assert turn.repeat is True and turn.status == "active"
    assert turn.assistant_message == "¿A qué hora quiere la demo?"
    saved = store.get(cid)
    assert [m.text for m in saved.messages[-2:]] == ["¿cómo?", "¿A qué hora quiere la demo?"]
    assert saved.messages[-1].repeat is True and saved.messages[-2].repeat is False
    assert saved.messages[0].text != turn.assistant_message   # la apertura no se repite


async def test_repeat_respects_the_text_if_the_model_wrote(store):
    """Si el modelo escribió algo antes de la herramienta, se usa su texto: no se agrega la respuesta
    anterior (no se duplica el audio)."""
    llm = FakeLLM(AgentTurn(assistant_message="Te repito: ¿a qué hora quiere la demo?", repeat=True))
    engine = ConversationEngine(llm, store)
    cid = start_with(engine, last_question="¿A qué hora quiere la demo?")
    _, turn = await engine.process_turn(cid, "¿cómo?")
    assert turn.assistant_message == "Te repito: ¿a qué hora quiere la demo?"
    saved = store.get(cid)
    assert saved.messages[-1].text == "Te repito: ¿a qué hora quiere la demo?"
    assert saved.messages[-1].repeat is True


async def test_repeat_ignores_handoff_legs_and_the_person(store):
    """La última respuesta excluye las piernas de derivación y lo que dijo la persona del equipo (la misma
    regla que la "última pregunta" del watchdog, app/voice/worker.py): cuenta la última voz real del agente."""
    engine = ConversationEngine(FakeLLM(AgentTurn(assistant_message="", repeat=True)), store)
    state, _ = engine.start_conversation("sales_discovery")
    state.messages += [Message(role="user", text="Quiero hablar con alguien de ventas"),
                       Message(role="assistant", text="Te paso con Ventas.", handoff="Ventas"),
                       Message(role="assistant", text="Hola, soy María de Ventas.", person="María",
                               handoff_leg="l1")]
    engine.store.save(state)
    _, turn = await engine.process_turn(state.conversation_id, "¿cómo?")
    assert turn.assistant_message == "Te paso con Ventas."


async def test_repeat_does_not_complete_nor_extract(store):
    """Un turno repetido no cambia el resultado: repeat no toca el status y la extracción no se dispara."""
    llm = FakeLLM(AgentTurn(assistant_message="", repeat=True), extractions=[{"contact_name": "Juan"}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine, last_question="¿Empresa?")
    state, turn = await engine.process_turn(cid, "¿cómo?")
    assert (turn.status, state.status) == ("active", "active")
    assert cid not in engine.extractions and llm.extract_calls == []


async def test_repeat_turn_is_in_the_history_as_a_plain_reply(store):
    """El historial del LLM no guarda la llamada a la herramienta de plataforma: el turno repetido queda
    como [user, assistant con la respuesta repetida] y el modelo no la repite como herramienta del cliente."""
    engine = ConversationEngine(FakeLLM(AgentTurn(assistant_message="", repeat=True)), store)
    cid = start_with(engine, last_question="¿Empresa?")
    await engine.process_turn(cid, "¿cómo?")
    state = store.get(cid)
    assert state.messages[-1].tools is None
    history = classic_history(state.messages, False)
    assert history[-2]["role"] == "user" and history[-2]["content"] == "¿cómo?"
    assert history[-1] == {"role": "assistant", "content": "¿Empresa?"}
    assert all("repeat_last_reply" not in json.dumps(m) for m in history)


async def test_a_repeat_turn_can_be_retracted(store):
    """La persona interrumpe la repetición: el turno se deshace como cualquier otro (settle_last_reply) y
    el siguiente recibe el mensaje completo."""
    engine = ConversationEngine(FakeLLM(AgentTurn(assistant_message="", repeat=True)), store)
    cid = start_with(engine, last_question="¿Empresa?")
    state, _ = await engine.process_turn(cid, "¿cómo?")
    n = len(state.messages)
    assert engine.retract_last_turn(cid)
    assert len(store.get(cid).messages) == n - 2


# ---------- re-análisis (engine.analyze con reset: POST /calls/{id}/analyze) ----------


async def test_reanalyze_overwrites_fields_and_summary(store):
    """Volver a correr pisa: lo que esta corrida no extrajo queda en null y el resumen se reemplaza
    (aunque no lo traiga). La traza se marca como re-análisis."""
    llm = FakeLLM(AgentTurn(assistant_message="Chau.", status="completed"))
    engine = ConversationEngine(llm, store)
    cid = start_with(engine, contact_name="Juan", company_name="Acme")
    state, _ = await turn_and_extract(engine, cid, "Chau.")
    state.progress.summary = "Juan no quiso."
    engine.store.save(state)

    async def extract(workflow, state):
        llm.extract_calls.append(len(state.messages))
        return Extraction(fields={"company_name": "Acme SA"}, summary="Ahora sí.")
    llm.extract = extract

    await engine.analyze(cid, reset=True, kind="reanalisis")
    state = store.get(cid)
    assert state.fields["company_name"] == "Acme SA" and state.fields["contact_name"] is None
    assert state.progress.summary == "Ahora sí."
    assert state.messages[-1].llm[-1]["kind"] == "reanalisis"


async def test_reanalyze_extractor_does_not_see_the_old_fields(store):
    """Con reset, el extractor ve una copia sin los datos viejos (KNOWN FIELDS vacío, sin resumen): no
    sesga la extracción. Sin reset los ve, y lo guardado no se pierde."""
    llm = FakeLLM(AgentTurn(assistant_message="Chau.", status="completed"))
    engine = ConversationEngine(llm, store)
    cid = start_with(engine, contact_name="Juan", company_name="Acme")
    state, _ = await turn_and_extract(engine, cid, "Chau.")
    state.progress.summary = "Viejo."
    engine.store.save(state)

    seen = []

    async def extract(workflow, state):
        seen.append((dict(state.fields), state.progress.summary))
        return Extraction(fields={})
    llm.extract = extract

    await engine.analyze(cid)
    assert seen[-1][0]["contact_name"] == "Juan" and seen[-1][1] == "Viejo."
    assert store.get(cid).fields["contact_name"] == "Juan"
    await engine.analyze(cid, reset=True, kind="reanalisis")
    assert all(v is None for v in seen[-1][0].values()) and seen[-1][1] is None
    state = store.get(cid)
    assert all(v is None for v in state.fields.values()) and state.progress.summary is None


async def test_reanalyze_keeps_the_old_data_if_the_llm_fails(store):
    """El reset no limpia antes del pedido: si el LLM falla, los datos viejos no se pierden."""
    class Boom(FakeLLM):
        async def extract(self, workflow, state):
            raise RuntimeError("llm down")

    engine = ConversationEngine(Boom(AgentTurn(assistant_message="Chau.", status="completed")), store)
    cid = start_with(engine, contact_name="Juan")
    await turn_and_extract(engine, cid, "Chau.")
    await engine.analyze(cid, reset=True, kind="reanalisis")
    state = store.get(cid)
    assert state.fields["contact_name"] == "Juan" and cid not in engine.extractions


async def test_reanalyze_waits_for_the_running_extraction(store):
    """Si ya hay una extracción en curso, no lanza otra: la espera (y si vence, la conversación queda
    con la que estaba corriendo)."""
    gate = asyncio.Event()

    class Slow(FakeLLM):
        async def extract(self, workflow, state):
            self.extract_calls.append(len(state.messages))
            await gate.wait()
            return await super().extract(workflow, state)

    llm = Slow(AgentTurn(assistant_message="Gracias.", status="completed"),
               extractions=[{"contact_name": "Juan"}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    await engine.process_turn(cid, "Chau.")
    assert cid in engine.extractions
    await engine.analyze(cid, timeout=0.01, reset=True, kind="reanalisis")
    assert len(llm.extract_calls) == 1 and cid in engine.extractions      # sigue la misma, no otra
    gate.set()
    await engine.wait_extraction(cid)
    state = store.get(cid)
    assert state.fields["contact_name"] == "Juan"
    assert state.messages[-1].llm[-1]["kind"] == "extraccion"


# ---------- analisis final de la cola de la app (engine.run_final_analysis) ----------


async def test_turn_without_analyze_does_not_extract(store):
    """Voz: el turno que termina no extrae en el proceso de la llamada; lo hace la cola de la app."""
    llm = FakeLLM(AgentTurn(assistant_message="Chau.", status="completed"), extractions=[{"contact_name": "Juan"}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    state, _ = await engine.process_turn(cid, "Soy Juan.", analyze=False)
    assert state.status == "completed"
    assert llm.extract_calls == [] and cid not in engine.extractions


async def test_final_analysis_saves_fields_and_trace(store):
    llm = FakeLLM(AgentTurn(assistant_message="Chau.", status="completed"), extractions=[{"contact_name": "Juan"}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    await engine.process_turn(cid, "Soy Juan.", analyze=False)
    await engine.run_final_analysis(cid, timeout=5)
    state = store.get(cid)
    assert state.fields["contact_name"] == "Juan" and llm.extract_calls == [3]
    assert [c["kind"] for c in state.messages[-1].llm] == ["turno", "extraccion"]
    assert cid not in engine.extractions


async def test_final_analysis_without_conversation_does_not_call_the_llm(store):
    llm = FakeLLM()
    engine = ConversationEngine(llm, store)
    await engine.run_final_analysis("no-existe", timeout=5)
    await engine.run_final_analysis(start_with(engine), timeout=5)     # solo la apertura
    assert llm.extract_calls == []


async def test_final_analysis_raises_the_extraction_error(store):
    """La cola decide si reintenta: la falla le llega, y los datos no cambian."""
    class Boom(FakeLLM):
        async def extract(self, workflow, state):
            raise ValueError("json invalido")

    engine = ConversationEngine(Boom(AgentTurn(assistant_message="Chau.", status="completed")), store)
    cid = start_with(engine, contact_name="Juan")
    await engine.process_turn(cid, "Chau.", analyze=False)
    with pytest.raises(ValueError):
        await engine.run_final_analysis(cid, timeout=5)
    assert store.get(cid).fields["contact_name"] == "Juan" and cid not in engine.extractions


async def test_final_analysis_timeout_cancels_without_saving(store):
    """Al vencer el tope la extraccion se cancela: no guarda tarde, despues de que otro intento la retomo."""
    gate = asyncio.Event()
    cancelled = []

    class Slow(FakeLLM):
        async def extract(self, workflow, state):
            try:
                await gate.wait()
            except asyncio.CancelledError:
                cancelled.append(True)
                raise
            return await super().extract(workflow, state)

    llm = Slow(AgentTurn(assistant_message="Chau.", status="completed"), extractions=[{"contact_name": "Juan"}])
    engine = ConversationEngine(llm, store)
    cid = start_with(engine)
    await engine.process_turn(cid, "Soy Juan.", analyze=False)
    with pytest.raises(TimeoutError):
        await engine.run_final_analysis(cid, timeout=0.05)
    assert cancelled == [True] and cid not in engine.extractions
    gate.set()
    await asyncio.sleep(0)
    state = store.get(cid)
    assert state.fields["contact_name"] is None and [c["kind"] for c in state.messages[-1].llm] == ["turno"]

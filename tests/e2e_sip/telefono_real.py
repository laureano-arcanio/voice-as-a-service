"""Prueba con el teléfono IP real de la LAN (`make e2e-sip-telefono` + `make e2e-sip-telefono-llamar`).

Espera a que el teléfono registre en el Asterisk del e2e (lo dice phones/status, el mismo archivo que lee la app),
entra a una room como agente y lo llama desde LiveKit con `sip_call_to=tel…`. Al atender manda una voz
(`audio/persona.wav`, el audio del agente hacia el teléfono), espera la voz de la persona (audio del teléfono hacia
el agente) y la tecla 1. No juzga el audio de oído: imprime lo recibido para que la persona confirme que escuchó
la voz y que se la oyó.
"""
import asyncio
import os
import sys
import time
import wave
from pathlib import Path

sys.path.insert(0, "/e2e")
import smoke

from livekit import api, rtc

RATE = 8000
USER = os.environ.get("REAL_PHONE_USER", "tel00000000000a")
STATUS = Path("/spool/phones/status")
VOICE = Path("/e2e/audio/persona.wav")


async def wait_online(seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            lines = STATUS.read_text().splitlines()
            state = dict(p for p in (line.split() for line in lines) if len(p) == 2).get(USER)
        except OSError:
            state = None
        if state == "online":
            return True
        await asyncio.sleep(2)
    return False


async def voice(source: rtc.AudioSource) -> None:
    # En tiempo real: el AudioSource descarta si se le encolan varios segundos de golpe (con un tono sin ritmo no
    # se escuchaba en el telefono; con persona.wav paced, si).
    with wave.open(str(VOICE)) as w:
        frames = w.readframes(w.getnframes())
    step = RATE // 50 * 2   # 20 ms de PCM 16 bits mono
    for i in range(0, len(frames), step):
        chunk = frames[i:i + step]
        await source.capture_frame(rtc.AudioFrame(chunk, RATE, 1, len(chunk) // 2))
        await asyncio.sleep(0.02)


async def main() -> int:
    lk = api.LiveKitAPI(os.environ["LIVEKIT_URL"].replace("ws", "http", 1),
                        os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"])
    await smoke.wait_ready(lk)
    trunk_id = await smoke.trunk(lk)
    print(f"Esperando que {USER} registre (hasta 15 minutos)…", flush=True)
    if not await wait_online(900):
        print(f"{USER} no registró: revisá los datos del teléfono y make e2e-sip-telefono", flush=True)
        await lk.aclose()
        return 1

    r = smoke.Room("e2e-telefono-real")
    await r.join()
    source = rtc.AudioSource(RATE, 1)
    track = rtc.LocalAudioTrack.create_audio_track("voz", source)
    await r.room.local_participant.publish_track(
        track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
    try:
        print("Registrado. Llamando desde LiveKit… atendé y marcá 1.", flush=True)
        result, status, secs = await smoke.dial(lk, trunk_id, r.name, USER, "telefono", ring=60)
        print(f"Resultado: {result} (SIP {status}) en {secs:.1f} s", flush=True)
        if result != "answered":
            return 1
        print("Atendió. Mandando la voz del agente (tenés que escucharla) y esperando tu voz y la tecla 1…", flush=True)
        await asyncio.sleep(1)
        await voice(source)
        await asyncio.sleep(2)
        await voice(source)
        await asyncio.sleep(20)
        digits = r.dtmf.get("telefono", [])
        audio = r.audio_peak.get("telefono", 0)
        ok = "1" in digits and audio > 500
        print(f"DTMF recibido: {digits}; audio del teléfono hacia el agente: {audio}. "
              f"{'OK' if ok else 'FALLA'}: "
              + ("llegó la tecla 1 y el audio del teléfono; confirmá de oído la voz del agente."
                 if ok else "falta la tecla 1 o no se escuchó la voz del teléfono."), flush=True)
        return 0 if ok else 1
    finally:
        await r.close(lk)
        await lk.aclose()



if __name__ == "__main__":
    code = asyncio.run(main())
    sys.stdout.flush()
    os._exit(code)

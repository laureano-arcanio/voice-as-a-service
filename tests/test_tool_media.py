"""Bloque `media` de las herramientas (docs/features/HERRAMIENTAS.md): contrato, extraccion, descarga, validacion y
estados. Usa la API falsa (scripts/tools/mock_api.py) con sus imagenes y videos reales, sin modelo."""
import base64
import io
import json
import threading
import time
from urllib.parse import urlencode

import pytest
import uvicorn
from PIL import Image
from pydantic import ValidationError

from app.llm import protocol
from app.tools import media as M
from app.tools import runtime
from app.tools import schema as S
from app.tools.runtime import ToolContext, ToolResult, ToolSpec
from scripts.tools import mock_api

from .tools_mock import free_port, mock_api_url, mock_server  # noqa: F401  (fixtures)


@pytest.fixture(scope="session")
def alt_mock_server():
    """Otra instancia de la API falsa en otro puerto: otro origen para la prueba de auth."""
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(mock_api.app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


class CaptureSink:
    """Sumidero de prueba que se queda con lo que valida/guarda y puede limitar `admit`."""
    shows = True

    def __init__(self, admit: int | None = None, reason: str | None = None, shows: bool = True):
        self.shows = shows
        self.admit_result = admit
        self.admit_reason = reason
        self.admitted: list[int] = []
        self.saved: list[tuple[ToolSpec, M.MediaItem]] = []

    def admit(self, n: int) -> tuple[int, str | None]:
        self.admitted.append(n)
        if self.admit_result is None:
            return n, None
        return min(n, self.admit_result), self.admit_reason

    async def save(self, spec: ToolSpec, item: M.MediaItem) -> str:
        self.saved.append((spec, item))
        return M.failed(item.reason) if item.reason else M.STATE_SENT


def media_definition(url: str, **media) -> dict:
    return {"description": "Trae fotos.",
            "http": {"method": "GET", "url": url},
            "media": {"items": "fotos", "url": "archivo.url", "type": "tipo", "caption": "descripcion", **media}}


def http_spec(url: str, media: dict | None = None, http: dict | None = None, response: dict | None = None) -> ToolSpec:
    definition = media_definition(url, **(media or {}))
    definition["http"].update(http or {})
    if response:
        definition["response"] = response
    return ToolSpec(slug="fotos", type="http", revision=1, tool=S.parse("http", definition))


async def run_http(url: str, *, sink=None, media: dict | None = None, http: dict | None = None,
                   secrets: dict | None = None, response: dict | None = None, channel: str = "whatsapp",
                   args: dict | None = None) -> ToolResult:
    spec = http_spec(url, media=media, http=http, response=response)
    ctx = ToolContext(conversation_id="conv-media", channel=channel, mode="whatsapp",
                      secrets=secrets or {}, media=sink)
    return await runtime.run(spec, args or {}, ctx)


# ---------- contrato y protocolo ----------

def test_media_contract_validation_and_description():
    tool = S.parse("http", media_definition("https://api.acme.com/x", max=3))
    assert tool.media is not None and tool.media.max == 3
    assert S.parse("http", media_definition("https://api.acme.com/x")).media.max == 5
    assert S.parse("code", {"description": "x", "code": "export default async function () {}",
                            "media": {"items": "fotos", "url": "url"}}).media.items == "fotos"
    # La descripcion suma MEDIA_NOTE despues de RESULT_NOTE solo si hay media.
    with_media = S.openai_tool("fotos", tool)["function"]["description"]
    assert with_media.endswith(f"{S.RESULT_NOTE} {S.MEDIA_NOTE}")
    # En un canal que no muestra medios (voz) la descripcion queda sin MEDIA_NOTE.
    without_note = S.openai_tool("fotos", tool, shows_media=False)["function"]["description"]
    assert without_note.endswith(S.RESULT_NOTE) and S.MEDIA_NOTE not in without_note
    without = S.openai_tool("fotos", S.parse("http", {"description": "Prueba.",
                                                     "http": {"url": "https://api.acme.com/x"}}))
    assert without["function"]["description"].endswith(S.RESULT_NOTE) and S.MEDIA_NOTE not in \
        without["function"]["description"]
    for bad, message in [
        ({"media": {"items": "fotos"}}, "url"),
        ({"media": {"url": "url"}}, "items"),
        ({"media": {"items": "fotos", "url": "url", "max": 0}}, "greater than or equal to 1"),
        ({"media": {"items": "fotos", "url": "url", "max": 6}}, "less than or equal to 5"),
        ({"media": {"items": "fotos", "url": "url", "extra": 1}}, "extra"),
        ({"media": {"items": "fotos..x", "url": "url"}}, "ruta invalida"),
        ({"media": {"items": "fotos", "url": "url", "caption": "a/b"}}, "ruta invalida"),
    ]:
        with pytest.raises(ValidationError, match=message):
            S.parse("http", {"description": "x", "http": {"url": "https://api.acme.com/x"}, **bad})


def test_protocol_lists_media_note_and_states():
    entries = {e["key"]: e for e in protocol.entries()}
    assert entries["media_note"]["text"] == S.MEDIA_NOTE
    assert entries["media_sent"]["text"] == M.STATE_SENT
    assert entries["media_channel"]["text"] == M.STATE_CHANNEL
    assert entries["media_failed"]["text"] == M.failed("<motivo>")
    assert set(entries["media_note"]["channels"]) == {"whatsapp", "webchat"}
    assert set(entries["media_sent"]["channels"]) == {"whatsapp", "webchat"}
    assert entries["media_channel"]["channels"] == ["voice"]
    for reason in M.REASONS:
        assert reason in entries["media_failed"]["label"]


# ---------- extraccion y lo que ve el modelo ----------

async def test_result_puts_media_before_data_and_hides_urls(mock_api_url):
    sink = CaptureSink()
    result = await run_http(mock_api_url + "/media/casos/foto,alfa", sink=sink)
    assert result.ok and len(result.media) == 2 and len(sink.saved) == 2
    body = json.loads(result.llm)
    assert list(body) == ["ok", "status", "media", "data"]
    assert [m["id"] for m in body["media"]] == ["m1", "m2"]
    assert body["media"][0] == {"id": "m1", "tipo": "imagen", "descripcion": "caso foto",
                               "estado": M.STATE_SENT}
    assert result.media[0] == {"tipo": "imagen", "descripcion": "caso foto", "host": "127.0.0.1",
                               "bytes": len(sink.saved[0][1].data), "estado": M.STATE_SENT}
    # La URL no esta en lo que ve el modelo, ni en los datos, ni en la traza; en la traza va el host.
    urls = [mock_api_url + "/media/foto", mock_api_url + "/media/alfa"]
    blob = json.dumps({"llm": result.llm, "data": result.data, "trace": result.trace(),
                       "media": result.media}, ensure_ascii=False)
    assert all(url not in blob for url in urls)
    assert all("archivo" in item and "url" not in item["archivo"] for item in result.data["fotos"])
    assert result.trace()["media"][0]["host"] == "127.0.0.1"


async def test_max_chars_cuts_data_and_keeps_media_first(mock_api_url):
    result = await run_http(mock_api_url + "/media/casos/foto", response={"max_chars": 200})
    assert '"media"' in result.llm and '"id": "m1"' in result.llm
    if '"data"' in result.llm:
        assert result.llm.index('"media"') < result.llm.index('"data"')
    else:
        assert len(result.llm) <= 200 + 10
    assert not result.llm.rstrip().endswith("}")


async def test_without_sink_or_hidden_channel_does_not_download(mock_api_url):
    mock_api.RECEIVED.clear()
    none = await run_http(mock_api_url + "/media/casos/foto,alfa", sink=None)
    assert json.loads(none.llm)["media"][0]["estado"] == M.STATE_CHANNEL
    assert none.media[0]["bytes"] is None and none.media[0]["host"] == "127.0.0.1"
    hidden = await run_http(mock_api_url + "/media/casos/foto", sink=CaptureSink(shows=False))
    assert json.loads(hidden.llm)["media"][0]["estado"] == M.STATE_CHANNEL
    assert [r["path"] for r in mock_api.RECEIVED] == ["/media/casos/foto,alfa", "/media/casos/foto"]
    assert "http://" not in none.llm and "http://" not in hidden.llm


async def test_extracts_max_and_strips_urls_of_all_items(mock_api_url):
    sink = CaptureSink()
    names = ",".join(["foto", "alfa"] * 4)
    result = await run_http(mock_api_url + "/media/casos/" + names, sink=sink)
    assert len(result.media) == 5 and len(sink.saved) == 5
    assert [m["id"] for m in json.loads(result.llm)["media"]] == ["m1", "m2", "m3", "m4", "m5"]
    items = result.data["fotos"]
    assert len(items) == 8 and all("url" not in item["archivo"] for item in items)
    downloads = [r for r in mock_api.RECEIVED if r["path"] in ("/media/foto", "/media/alfa")]
    assert len(downloads) == 5


async def test_items_may_be_a_single_object(mock_api_url):
    result = await run_http(mock_api_url + "/media/uno", media={"items": "foto"}, sink=CaptureSink())
    assert len(result.media) == 1 and json.loads(result.llm)["media"][0]["descripcion"] == "Una sola foto"


async def test_admit_limits_downloads_and_records_rejected(mock_api_url):
    sink = CaptureSink(admit=1, reason=M.REASON_LIMIT)
    result = await run_http(mock_api_url + "/media/casos/foto,alfa", sink=sink)
    assert sink.admitted == [2]
    assert [r["path"] for r in mock_api.RECEIVED] == ["/media/casos/foto,alfa", "/media/foto"]
    assert len(sink.saved) == 2 and sink.saved[1][1].reason == M.REASON_LIMIT
    media = json.loads(result.llm)["media"]
    assert [m["estado"] for m in media] == [M.STATE_SENT, M.failed(M.REASON_LIMIT)]
    assert result.media[1]["bytes"] is None

    mock_api.RECEIVED.clear()
    plan_sink = CaptureSink(admit=0, reason=M.REASON_PLAN)
    planned = await run_http(mock_api_url + "/media/casos/foto", sink=plan_sink)
    assert [r["path"] for r in mock_api.RECEIVED] == ["/media/casos/foto"]
    assert json.loads(planned.llm)["media"][0]["estado"] == M.failed(M.REASON_PLAN)


# ---------- validacion de imagenes y video ----------

def test_same_origin_normalizes_default_ports():
    assert M.same_origin("https://api.acme.com/x", "https://api.acme.com:443/foto")
    assert not M.same_origin("https://api.acme.com/x", "http://api.acme.com/foto")
    assert not M.same_origin("https://api.acme.com/x", "https://api.acme.com:8443/foto")
    assert not M.same_origin("https://api.acme.com/x", "https://otro.acme.com/foto")
    assert not M.same_origin("https://api.acme.com/x", "https://api.acme.com@otro.com/foto")


def test_image_side_is_limited_to_1600_and_gif_first_frame_is_accepted():
    big = Image.new("RGB", (2400, 1200), (1, 2, 3))
    buf = io.BytesIO()
    big.save(buf, "JPEG")
    out = M._normalize(buf.getvalue(), None)
    assert (out.width, out.height, out.mime) == (1600, 800, "image/jpeg")
    frames = [Image.new("RGB", (30, 20), color) for color in ((255, 0, 0), (0, 0, 255))]
    gif = io.BytesIO()
    frames[0].save(gif, "GIF", save_all=True, append_images=[frames[1]])
    gif_out = M._normalize(gif.getvalue(), None)
    assert (gif_out.tipo, gif_out.mime, gif_out.width, gif_out.height) == (M.IMAGE, "image/jpeg", 30, 20)


def test_truncated_video_is_rejected():
    data = mock_api._media_mp4("libx264", True, True)
    out = M._normalize(data[:80], None)
    assert out.reason == M.REASON_INVALID and out.data is None


async def test_image_exif_and_alpha_are_normalized(mock_api_url):
    sink = CaptureSink()
    result = await run_http(mock_api_url + "/media/casos/foto,alfa", sink=sink)
    assert [m["estado"] for m in json.loads(result.llm)["media"]] == [M.STATE_SENT, M.STATE_SENT]
    jpeg = sink.saved[0][1]
    assert (jpeg.tipo, jpeg.mime, jpeg.ext) == (M.IMAGE, "image/jpeg", "jpg")
    # EXIF orientacion 6: la foto de 80x40 queda vertical de 40x80; sin EXIF en la salida.
    assert (jpeg.width, jpeg.height) == (40, 80)
    assert b"EXIF secreto" not in jpeg.data and b"Exif" not in jpeg.data
    out_img = Image.open(io.BytesIO(jpeg.data))
    assert out_img.format == "JPEG" and out_img.size == (40, 80)
    alpha = sink.saved[1][1]
    assert (alpha.tipo, alpha.mime, alpha.ext) == (M.IMAGE, "image/png", "png")
    out_alpha = Image.open(io.BytesIO(alpha.data))
    assert out_alpha.mode == "RGBA" and out_alpha.size == (60, 30)


async def test_video_h264_aac_is_remuxed_without_metadata_and_with_faststart(mock_api_url):
    import av
    sink = CaptureSink()
    result = await run_http(mock_api_url + "/media/casos/video", sink=sink)
    assert json.loads(result.llm)["media"][0]["estado"] == M.STATE_SENT
    video = sink.saved[0][1]
    assert (video.tipo, video.mime, video.ext) == (M.VIDEO, "video/mp4", "mp4")
    assert (video.width, video.height) == (64, 48) and 900 <= (video.duration_ms or 0) <= 1100
    assert b"GPS secreto" not in video.data and b"Video de prueba" not in video.data
    assert video.data.find(b"moov") < video.data.find(b"mdat")
    with av.open(io.BytesIO(video.data)) as out:
        assert [(s.type, s.codec_context.name) for s in out.streams] == [("video", "h264"), ("audio", "aac")]
        assert "title" not in out.metadata and "comment" not in out.metadata


async def test_pixel_bomb_h265_text_and_type_mismatch_are_rejected(mock_api_url):
    sink = CaptureSink()
    result = await run_http(mock_api_url + "/media/casos/bomba,video_h265,texto", sink=sink)
    states = [m["estado"] for m in json.loads(result.llm)["media"]]
    assert states == [M.failed(M.REASON_TOO_LARGE), M.failed(M.REASON_INVALID), M.failed(M.REASON_INVALID)]
    assert [item.tipo for _, item in sink.saved] == [M.IMAGE, M.VIDEO, None]
    assert all(item.data is None and item.mime is None for _, item in sink.saved)
    mismatch_sink = CaptureSink()
    mismatched = await run_http(mock_api_url + "/media/casos/foto?tipo=video", sink=mismatch_sink)
    assert json.loads(mismatched.llm)["media"][0]["estado"] == M.failed(M.REASON_INVALID)
    assert mismatched.media[0]["bytes"] is None


async def test_redirect_and_http_error_have_fixed_states_and_no_body_text(mock_api_url):
    result = await run_http(mock_api_url + "/media/casos/redirige,error", sink=CaptureSink())
    media = json.loads(result.llm)["media"]
    assert [m["estado"] for m in media] == [M.failed(M.REASON_REDIRECT), M.failed("HTTP 500")]
    assert "texto de la API" not in result.llm and "texto de la API" not in json.dumps(result.media)
    # La redireccion no se sigue.
    assert "/media/foto" not in [r["path"] for r in mock_api.RECEIVED]


async def test_timeout_is_total_and_parallel_and_keeps_finished_items(mock_api_url, monkeypatch):
    monkeypatch.setattr(M, "DOWNLOAD_TIMEOUT_S", 0.25)
    urls = f"{mock_api_url}/media/foto,{mock_api_url}/media/lento?segundos=0.6"
    started = time.perf_counter()
    result = await run_http(mock_api_url + "/media/items?" + urlencode({"urls": urls}), sink=CaptureSink())
    elapsed = time.perf_counter() - started
    assert elapsed < 1.5
    media = json.loads(result.llm)["media"]
    assert [m["estado"] for m in media] == [M.STATE_SENT, M.failed(M.REASON_TIMEOUT)]


async def test_oversized_download_is_rejected(mock_api_url):
    started = time.perf_counter()
    result = await run_http(mock_api_url + "/media/casos/grande", sink=CaptureSink())
    assert time.perf_counter() - started < 2
    assert json.loads(result.llm)["media"][0]["estado"] == M.failed(M.REASON_TOO_LARGE)


# ---------- auth y SSRF ----------

async def test_http_auth_goes_only_to_same_origin(mock_api_url, alt_mock_server):
    urls = f"{mock_api_url}/media/foto,{alt_mock_server}/media/foto"
    result = await run_http(mock_api_url + "/media/items?" + urlencode({"urls": urls}),
                            http={"auth": {"type": "bearer", "secret": "MOCK_TOKEN"}},
                            secrets={"MOCK_TOKEN": mock_api.TOKEN}, sink=CaptureSink())
    assert [m["estado"] for m in json.loads(result.llm)["media"]] == [M.STATE_SENT, M.STATE_SENT]
    downloads = [r for r in mock_api.RECEIVED if r["path"] == "/media/foto"]
    assert len(downloads) == 2
    by_host = {r["headers"]["host"]: r for r in downloads}
    same = by_host[mock_api_url.split("://", 1)[1]]
    other = by_host[alt_mock_server.split("://", 1)[1]]
    assert same["headers"].get("authorization") == f"Bearer {mock_api.TOKEN}"
    assert "authorization" not in other["headers"]
    assert mock_api.TOKEN not in result.llm and mock_api.TOKEN not in json.dumps(result.trace())


async def test_basic_auth_goes_to_same_origin_media(mock_api_url):
    result = await run_http(mock_api_url + "/media/casos/foto",
                            http={"auth": {"type": "basic", "username": "atentina", "secret": "MOCK_PASSWORD"}},
                            secrets={"MOCK_PASSWORD": mock_api.PASSWORD}, sink=CaptureSink())
    assert json.loads(result.llm)["media"][0]["estado"] == M.STATE_SENT
    download = next(r for r in mock_api.RECEIVED if r["path"] == "/media/foto")
    expected = "Basic " + base64.b64encode(f"atentina:{mock_api.PASSWORD}".encode()).decode()
    assert download["headers"].get("authorization") == expected
    assert mock_api.PASSWORD not in result.llm and mock_api.PASSWORD not in json.dumps(result.trace())


async def test_api_key_in_query_goes_to_same_origin_media(mock_api_url):
    result = await run_http(mock_api_url + "/media/casos/foto",
                            http={"auth": {"type": "api_key", "secret": "MOCK_KEY", "name": "key", "in": "query"}},
                            secrets={"MOCK_KEY": mock_api.API_KEY}, sink=CaptureSink())
    assert json.loads(result.llm)["media"][0]["estado"] == M.STATE_SENT
    downloads = [r for r in mock_api.RECEIVED if r["path"] == "/media/foto"]
    assert downloads and downloads[0]["query"].get("key") == mock_api.API_KEY
    assert mock_api.API_KEY not in result.llm and mock_api.API_KEY not in json.dumps(result.trace())


async def apply_code_media(urls: list[str], allowed_hosts: list[str], sink) -> ToolResult:
    tool = S.parse("code", {"description": "x", "code": "export default async function () { return {}; }",
                            "allowed_hosts": allowed_hosts,
                            "media": {"items": "fotos", "url": "archivo.url"}})
    spec = ToolSpec(slug="codigo", type="code", revision=1, tool=tool)
    result = ToolResult(ok=True, data={"fotos": [{"archivo": {"url": url}} for url in urls]})
    ctx = ToolContext(conversation_id="c", channel="whatsapp", secrets={"MOCK_TOKEN": mock_api.TOKEN},
                      media=sink)
    await M.apply(spec, result, ctx)
    return runtime.finish(spec, result, ctx, runtime.Redactor(ctx.secrets, ctx.hidden_values()))


async def test_code_media_requires_allowed_host_and_sends_no_auth(mock_api_url):
    host_port = mock_api_url.split("://", 1)[1]
    sink = CaptureSink()
    result = await apply_code_media([mock_api_url + "/media/foto"], [host_port], sink)
    assert json.loads(result.llm)["media"][0]["estado"] == M.STATE_SENT
    download = next(r for r in mock_api.RECEIVED if r["path"] == "/media/foto")
    assert "authorization" not in download["headers"]

    mock_api.RECEIVED.clear()
    denied = await apply_code_media([mock_api_url + "/media/foto"], ["api.otro.com"], CaptureSink())
    assert json.loads(denied.llm)["media"][0]["estado"] == M.failed(M.REASON_BLOCKED)
    assert mock_api.RECEIVED == []
    # Sin puerto en allowed_hosts es 443: no vale para el puerto de la API.
    wrong_port = await apply_code_media([mock_api_url + "/media/foto"], ["127.0.0.1"], CaptureSink())
    assert json.loads(wrong_port.llm)["media"][0]["estado"] == M.failed(M.REASON_BLOCKED)
    assert mock_api.RECEIVED == []


async def test_media_urls_help_ssrf_and_do_not_leak(monkeypatch):
    monkeypatch.setattr(runtime, "PRIVATE_HOSTS", set())
    urls = ["http://example.com/foto", "https://example.com:8080/foto", "https://10.0.0.5/foto",
            "https://169.254.169.254/latest", "https://user:pass@example.com/foto"]
    tool = S.parse("http", media_definition("https://api.acme.com/datos"))
    spec = ToolSpec(slug="fotos", type="http", revision=1, tool=tool)
    result = ToolResult(ok=True, data={"fotos": [{"archivo": {"url": url}, "descripcion": "x"} for url in urls]})
    ctx = ToolContext(conversation_id="c", channel="whatsapp", media=CaptureSink())
    await M.apply(spec, result, ctx)
    result = runtime.finish(spec, result, ctx, runtime.Redactor(ctx.secrets, ctx.hidden_values()))
    states = [m["estado"] for m in json.loads(result.llm)["media"]]
    assert states == [M.failed(M.REASON_BLOCKED)] * len(urls)
    blob = json.dumps({"llm": result.llm, "data": result.data, "trace": result.trace()}, ensure_ascii=False)
    assert all(url not in blob for url in urls)
    assert "user:pass" not in blob

"""Canal de WhatsApp (app/whatsapp/channel.py): destino, wamid, audio y clasificacion de errores por canal."""
import datetime

import pytest

from app.db import utcnow
from app.models import WaMediaUpload
from app.whatsapp.channel import (
    CLOUD,
    QR,
    CloudChannel,
    QrChannel,
    capabilities,
    for_account,
    recipient,
)
from app.whatsapp.graph import GraphError, MediaTooLarge


class FakeGraph:
    def __init__(self):
        self.sent: list[tuple] = []
        self.reads: list[tuple] = []
        self.uploaded: list[tuple] = []
        self.upload_meta: list[tuple] = []
        self.audios: list[tuple] = []
        self.images: list[tuple] = []
        self.videos: list[tuple] = []
        self.image_calls: list[tuple] = []
        self.fail_image_for: dict[str, GraphError] = {}
        self.media_calls: list[str] = []
        self.downloads: list[tuple] = []
        self.media = {"url": "https://lookaside.fbsbx.com/media/1", "mime_type": "audio/ogg; codecs=opus",
                      "file_size": 10}
        self.download_data = b"OggS-entrante"
        self.response: dict = {"messages": [{"id": "wamid.c1"}]}
        self.closed = 0

    async def send_text(self, pnid, to, body):
        self.sent.append(("text", pnid, to, body))
        return self.response

    async def send_template(self, pnid, to, name, language, params=None):
        self.sent.append(("template", pnid, to, name, language, params))
        return self.response

    async def upload_media(self, pnid, data, mime_type="audio/ogg", filename="respuesta.ogg"):
        self.uploaded.append((pnid, data))
        self.upload_meta.append((pnid, mime_type, filename))
        return f"media.up{len(self.uploaded)}"

    async def send_audio(self, pnid, to, media_id, voice=True):
        self.audios.append((pnid, to, media_id, voice))
        return self.response

    async def send_image(self, pnid, to, media_id, caption=None):
        self.image_calls.append((pnid, to, media_id, caption))
        failure = self.fail_image_for.pop(media_id, None)
        if failure is not None:
            raise failure
        self.images.append((pnid, to, media_id, caption))
        return self.response

    async def send_video(self, pnid, to, media_id, caption=None):
        self.videos.append((pnid, to, media_id, caption))
        return self.response

    async def mark_read(self, pnid, wamid):
        self.reads.append((pnid, wamid))

    async def get_media(self, media_id, phone_number_id=None):
        self.media_calls.append(media_id)
        return self.media

    async def download_media(self, url, max_bytes):
        self.downloads.append((url, max_bytes))
        return self.download_data

    async def aclose(self):
        self.closed += 1


class FakeQr:
    def __init__(self, session_id="qr" + "a" * 30):
        self.session_id = session_id
        self.texts: list[tuple] = []
        self.audios: list[tuple] = []
        self.medias: list[tuple] = []
        self.reads: list[str] = []
        self.downloads: list[tuple] = []
        self.data = b"OggS-entrante"
        self.closed = 0

    async def send_text(self, to, body):
        self.texts.append((to, body))
        return "W1"

    async def send_audio(self, to, data, voice=True):
        self.audios.append((to, data, voice))
        return "W2"

    async def send_media(self, to, data, kind, mime, caption=""):
        self.medias.append((to, data, kind, mime, caption))
        return "W3"

    async def mark_read(self, raw_id):
        self.reads.append(raw_id)

    async def download(self, media_id, max_bytes):
        self.downloads.append((media_id, max_bytes))
        return self.data

    async def aclose(self):
        self.closed += 1


def test_capabilities_and_recipient():
    assert capabilities("qr") is QR
    assert (QR.templates, QR.quick_reply, QR.window_24h) == (False, False, False)
    for source in ("manual", "embedded_signup", "coexistence", "own_app"):
        assert capabilities(source) == CLOUD
    assert (CLOUD.templates, CLOUD.quick_reply, CLOUD.window_24h) == (True, True, True)
    assert recipient("5493510000000") == "543510000000"
    assert recipient("543510000000") == "543510000000"
    assert recipient("123") == "123"


async def test_cloud_channel_destination_wamid_and_messages():
    graph = FakeGraph()
    ch = CloudChannel(graph, "PNID")
    assert ch.caps is CLOUD
    assert await ch.send_text("5493510000000", "hola") == "wamid.c1"
    assert await ch.send_template("543510000000", "tpl", "es_AR", ["a"]) == "wamid.c1"
    assert await ch.send_voice_note("5493510000000", b"OggS-out") == "wamid.c1"
    assert graph.sent == [
        ("text", "PNID", "543510000000", "hola"),
        ("template", "PNID", "543510000000", "tpl", "es_AR", ["a"]),
    ]
    assert graph.uploaded == [("PNID", b"OggS-out")]
    assert graph.audios == [("PNID", "543510000000", "media.up1", True)]
    await ch.mark_read("wamid.c1")
    assert graph.reads == [("PNID", "wamid.c1")]
    # Sin messages en la respuesta: wamid None.
    graph.response = {"messages": []}
    assert await ch.send_text("543510000000", "hola") is None
    graph.response = {}
    assert await ch.send_text("543510000000", "hola") is None
    await ch.aclose()
    assert graph.closed == 1


async def test_qr_channel_destination_wamid_and_messages():
    client = FakeQr()
    ch = QrChannel(client)
    sid = client.session_id
    assert ch.caps is QR
    assert await ch.send_text("5493510000000", "hola") == f"{sid}:W1"
    assert client.texts == [("5493510000000", "hola")]     # sin quitar el 9
    assert await ch.send_voice_note("5493510000000", b"OggS-out") == f"{sid}:W2"
    assert client.audios == [("5493510000000", b"OggS-out", True)]
    assert await ch.send_media("5493510000000", "image", b"\xff\xd8jpeg", "image/jpeg", "Foto", "a" * 64) == (
        f"{sid}:W3")
    assert client.medias == [("5493510000000", b"\xff\xd8jpeg", "image", "image/jpeg", "Foto")]
    await ch.mark_read(f"{sid}:W1")
    await ch.mark_read("W2")
    assert client.reads == ["W1", "W2"]
    with pytest.raises(GraphError) as err:
        await ch.send_template("5493510000000", "tpl", "es_AR")
    assert err.value.status == 501
    await ch.aclose()
    assert client.closed == 1


async def test_cloud_fetch_audio():
    graph = FakeGraph()
    ch = CloudChannel(graph, "PNID")
    assert await ch.fetch_audio({"id": "M1", "mime_type": "audio/ogg"}, 100) == (
        b"OggS-entrante", "audio/ogg; codecs=opus")
    assert graph.media_calls == ["M1"]
    assert graph.downloads == [("https://lookaside.fbsbx.com/media/1", 100)]
    # Sin mime en la metadata: el del payload; y sin file_size se baja igual.
    graph.media = {"url": "https://lookaside.fbsbx.com/media/2"}
    assert await ch.fetch_audio({"id": "M2", "mime_type": "audio/ogg"}, 100) == (
        b"OggS-entrante", "audio/ogg")
    # file_size sobre el tope: no se baja.
    graph.media = {"url": "https://lookaside.fbsbx.com/media/3", "file_size": 101}
    with pytest.raises(MediaTooLarge):
        await ch.fetch_audio({"id": "M3"}, 100)
    assert graph.downloads == [("https://lookaside.fbsbx.com/media/1", 100),
                               ("https://lookaside.fbsbx.com/media/2", 100)]
    # Sin id o sin url: GraphError.
    with pytest.raises(GraphError):
        await ch.fetch_audio({}, 100)
    graph.media = {"file_size": 1}
    with pytest.raises(GraphError):
        await ch.fetch_audio({"id": "M4"}, 100)


async def test_qr_fetch_audio():
    client = FakeQr()
    ch = QrChannel(client)
    assert await ch.fetch_audio({"id": "A1", "mime_type": "audio/ogg; codecs=opus"}, 100) == (
        b"OggS-entrante", "audio/ogg; codecs=opus")
    assert client.downloads == [("A1", 100)]
    # Sin mime en el payload: el del checkpoint de audio.
    assert await ch.fetch_audio({"id": "A2"}, 100) == (b"OggS-entrante", "audio/ogg; codecs=opus")
    with pytest.raises(GraphError):
        await ch.fetch_audio({}, 100)
    assert client.downloads == [("A1", 100), ("A2", 100)]


@pytest.mark.parametrize(("error", "reason"), [
    (GraphError("bad token", status=401), "token_rejected"),
    (GraphError("bad token", code=190, status=400), "token_rejected"),
    (GraphError("rechazado", code=131047, status=400), None),
    (GraphError("sin respuesta", status=0), None),
])
def test_cloud_account_reason(error, reason):
    assert CloudChannel(FakeGraph(), "PNID").account_reason(error) == reason


@pytest.mark.parametrize(("status", "reason"), [
    (429, "send_limit"),
    (409, "not_connected"),
    (404, "not_connected"),
    (0, "channel_unavailable"),
    (401, "channel_unavailable"),
    (500, "channel_unavailable"),
    (503, "channel_unavailable"),
    (400, None),
])
def test_qr_account_reason(status, reason):
    ch = QrChannel(FakeQr())
    assert ch.account_reason(GraphError("sidecar", status=status)) == reason


async def test_for_account_builds_channel_with_factories():
    graphs: list[str] = []
    qrs: list[str] = []
    graph = FakeGraph()
    qclient = FakeQr()

    def graph_factory(token):
        graphs.append(token)
        return graph

    def qr_factory(session_id):
        qrs.append(session_id)
        return qclient

    cloud = for_account("manual", "PNID", "token-1", graph_factory, qr_factory)
    assert isinstance(cloud, CloudChannel)
    assert graphs == ["token-1"] and qrs == []
    qr_channel = for_account("qr", qclient.session_id, "", graph_factory, qr_factory)
    assert isinstance(qr_channel, QrChannel)
    assert graphs == ["token-1"] and qrs == [qclient.session_id]
    await cloud.aclose()
    await qr_channel.aclose()
    assert (graph.closed, qclient.closed) == (1, 1)


async def test_cloud_send_media_uses_and_renews_cache(sessions):
    graph = FakeGraph()
    ch = CloudChannel(graph, "PNID", account_id="acc-1", sessions=sessions)
    sha = "a" * 64
    data, mime, caption = b"\xff\xd8jpeg", "image/jpeg", "La fachada"

    assert await ch.send_media("5493510000000", "image", data, mime, caption, sha) == "wamid.c1"
    assert graph.uploaded == [("PNID", data)]
    assert graph.upload_meta == [("PNID", "image/jpeg", "image.jpg")]
    assert graph.images == [("PNID", "543510000000", "media.up1", caption)]
    with sessions() as s:
        assert s.get(WaMediaUpload, ("acc-1", sha)).media_id == "media.up1"

    # Segunda vez con el mismo sha: no sube, usa el media_id cacheado.
    await ch.send_media("5493510000000", "image", data, mime, caption, sha)
    assert len(graph.uploaded) == 1
    assert graph.image_calls[-1][2] == "media.up1"

    # Cache vencida (25 dias): sube y renueva la fila.
    with sessions() as s:
        row = s.get(WaMediaUpload, ("acc-1", sha))
        row.uploaded_at = utcnow() - datetime.timedelta(days=26)
        s.commit()
    await ch.send_media("5493510000000", "image", data, mime, caption, sha)
    assert len(graph.uploaded) == 2
    assert graph.image_calls[-1][2] == "media.up2"
    with sessions() as s:
        assert s.get(WaMediaUpload, ("acc-1", sha)).media_id == "media.up2"

    # Otra cuenta no usa la cache de la primera.
    other = CloudChannel(graph, "PNID", account_id="acc-2", sessions=sessions)
    await other.send_media("5493510000000", "image", data, mime, caption, sha)
    assert len(graph.uploaded) == 3


async def test_cloud_send_media_cached_id_rejected_uploads_once_more(sessions):
    graph = FakeGraph()
    ch = CloudChannel(graph, "PNID", account_id="acc-1", sessions=sessions)
    sha = "b" * 64
    data = b"\xff\xd8jpeg"

    await ch.send_media("5493510000000", "image", data, "image/jpeg", "Foto", sha)
    assert len(graph.uploaded) == 1

    # El envio con el id cacheado falla por el medio: borra la cache, sube una vez mas y reintenta.
    graph.fail_image_for["media.up1"] = GraphError("media expired", code=131052, status=400)
    assert await ch.send_media("5493510000000", "image", data, "image/jpeg", "Foto", sha) == "wamid.c1"
    assert [c[2] for c in graph.image_calls] == ["media.up1", "media.up1", "media.up2"]
    assert len(graph.uploaded) == 2
    with sessions() as s:
        assert s.get(WaMediaUpload, ("acc-1", sha)).media_id == "media.up2"


async def test_cloud_send_media_auth_error_is_not_retried(sessions):
    graph = FakeGraph()
    ch = CloudChannel(graph, "PNID", account_id="acc-1", sessions=sessions)
    sha = "c" * 64
    await ch.send_media("5493510000000", "image", b"\xff\xd8jpeg", "image/jpeg", "", sha)

    graph.fail_image_for["media.up1"] = GraphError("bad token", code=190, status=400)
    with pytest.raises(GraphError) as err:
        await ch.send_media("5493510000000", "image", b"\xff\xd8jpeg", "image/jpeg", "", sha)
    assert err.value.code == 190
    assert len(graph.uploaded) == 1
    with sessions() as s:
        assert s.get(WaMediaUpload, ("acc-1", sha)).media_id == "media.up1"


async def test_cloud_send_media_cached_id_rejected_twice_raises_after_one_retry(sessions):
    graph = FakeGraph()
    ch = CloudChannel(graph, "PNID", account_id="acc-1", sessions=sessions)
    sha = "e" * 64
    data = b"\xff\xd8jpeg"
    await ch.send_media("5493510000000", "image", data, "image/jpeg", "", sha)

    graph.fail_image_for["media.up1"] = GraphError("media expired", code=131052, status=400)
    graph.fail_image_for["media.up2"] = GraphError("media expired", code=131052, status=400)
    with pytest.raises(GraphError):
        await ch.send_media("5493510000000", "image", data, "image/jpeg", "", sha)
    assert len(graph.uploaded) == 2
    assert [c[2] for c in graph.image_calls] == ["media.up1", "media.up1", "media.up2"]


async def test_cloud_send_media_video_and_invalid_kind(sessions):
    graph = FakeGraph()
    ch = CloudChannel(graph, "PNID")
    await ch.send_media("5493510000000", "video", b"\x00\x00mp4", "video/mp4", "Video", "d" * 64)
    assert graph.upload_meta == [("PNID", "video/mp4", "video.mp4")]
    assert graph.videos == [("PNID", "543510000000", "media.up1", "Video")]
    with pytest.raises(GraphError) as err:
        await ch.send_media("5493510000000", "document", b"x", "application/pdf", "", "d" * 64)
    assert err.value.status == 400
    with pytest.raises(GraphError):
        await ch.send_media("5493510000000", "image", b"", "image/jpeg", "", "d" * 64)

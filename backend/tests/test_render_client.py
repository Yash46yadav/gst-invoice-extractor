import io
import zipfile
import httpx
import pytest
from backend.app.services import render_client as renderer
from backend.app.services.extraction import ExtractionError


@pytest.mark.parametrize('code', list(renderer.DOCUMENT_ERRORS))
def test_renderer_public_document_errors_survive_transport(monkeypatch, code):
    transport = httpx.MockTransport(lambda request: httpx.Response(422, stream=httpx.ByteStream(code)))
    monkeypatch.setattr(httpx, 'HTTPTransport', lambda **kwargs: transport)
    with pytest.raises(ExtractionError, match=code.decode()):
        renderer.render_archive('/synthetic/socket', b'fixture')


@pytest.mark.parametrize('status,kind,body', [(503,'text/plain',b'private'), (200,'text/plain',b'bad'), (200,'application/zip',b'')])
def test_renderer_invalid_responses_are_safe(monkeypatch, status, kind, body):
    transport = httpx.MockTransport(lambda request: httpx.Response(status, headers={'content-type':kind}, stream=httpx.ByteStream(body)))
    monkeypatch.setattr(httpx, 'HTTPTransport', lambda **kwargs: transport)
    with pytest.raises(ExtractionError, match='RENDERER_UNAVAILABLE'):
        renderer.render_archive('/synthetic/socket', b'fixture')


def test_preview_reads_only_expected_png(monkeypatch):
    buffer = io.BytesIO()
    png = renderer.PNG_SIGNATURE + b'synthetic'
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('1.png', png)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, headers={'content-type':'application/zip'}, stream=httpx.ByteStream(buffer.getvalue())))
    monkeypatch.setattr(httpx, 'HTTPTransport', lambda **kwargs: transport)
    assert renderer.render_preview('/synthetic/socket', b'fixture', 1) == png


@pytest.mark.parametrize('body', [b'invalid zip', b''])
def test_corrupt_archive_rejected(monkeypatch, body):
    monkeypatch.setattr(renderer, 'render_archive', lambda *args: body)
    with pytest.raises(ExtractionError, match='RENDERER_UNAVAILABLE'):
        renderer.render_preview('/synthetic/socket', b'fixture', 1)

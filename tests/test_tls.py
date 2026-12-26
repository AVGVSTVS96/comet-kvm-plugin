import hashlib
import ssl
from datetime import UTC, datetime

import pytest
import trustme
from aiohttp import test_utils, web
from conftest import FakeComet

from comet_kvm import CometError
from comet_kvm.client import Comet
from comet_kvm.config import Endpoint

pytestmark = pytest.mark.anyio


@pytest.fixture
async def https_comet(tmp_path, request):
    ca = trustme.CA()
    if getattr(request, "param", None) == "expired-localhost":
        cert = ca.issue_cert(
            "localhost",
            common_name="localhost",
            not_before=datetime(1970, 1, 1, tzinfo=UTC),
            not_after=datetime(1979, 12, 31, tzinfo=UTC),
        )
    else:
        cert = ca.issue_cert("lab.invalid")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    cert.configure_cert(context)

    fake = FakeComet()
    fake.ca_file = str(tmp_path / "ca.pem")
    ca.cert_pem.write_to_path(fake.ca_file)
    der = ssl.PEM_cert_to_DER_cert(cert.cert_chain_pems[0].bytes().decode())
    fake.pin = hashlib.sha256(der).digest()

    server = test_utils.TestServer(fake.app(), host="127.0.0.1")
    await server.start_server(ssl=context)
    try:
        fake.port = server.port
        yield fake
    finally:
        await server.close()


async def login(fake, host="lab.invalid", **options):
    endpoint = Endpoint(
        url=f"https://{host}:{fake.port}",
        address="127.0.0.1",
        password="secret",
        **options,
    )
    client = Comet(endpoint)
    try:
        async with client.operation():
            await client.request("GET", "/api/auth/check")
    finally:
        await client.close()


@pytest.mark.parametrize("openssl", [False, True])
async def test_pinned_certificate_with_address_override(https_comet, openssl):
    pin = https_comet.pin
    await login(https_comet, cert_sha256=pin.hex(":").upper() if openssl else pin.hex())
    assert https_comet.logins == 1


@pytest.mark.parametrize("https_comet", ["expired-localhost"], indirect=True)
async def test_pin_accepts_expired_localhost_certificate_at_another_host(https_comet):
    with pytest.raises(CometError, match="certificate rejected"):
        await login(https_comet, ca_file=https_comet.ca_file)
    assert https_comet.logins == 0

    await login(https_comet, cert_sha256=https_comet.pin.hex())
    assert https_comet.logins == 1


async def test_wrong_pin_rejected_before_login(https_comet):
    with pytest.raises(CometError, match="does not match cert_sha256"):
        await login(https_comet, cert_sha256="00" * 32)
    assert https_comet.logins == 0


async def test_unpinned_connection_requires_trusted_ca(https_comet):
    with pytest.raises(CometError, match="certificate rejected"):
        await login(https_comet)
    assert https_comet.logins == 0

    await login(https_comet, ca_file=https_comet.ca_file)
    assert https_comet.logins == 1


async def test_trusted_ca_still_checks_url_hostname(https_comet):
    with pytest.raises(CometError, match="certificate rejected"):
        await login(https_comet, host="other.invalid", ca_file=https_comet.ca_file)
    assert https_comet.logins == 0


@pytest.mark.parametrize("route", ["login", "ws"])
async def test_login_and_control_stay_on_the_configured_endpoint(monkeypatch, route):
    other = FakeComet()
    async with test_utils.TestServer(other.app()) as destination:

        async def redirect(request):
            raise web.HTTPTemporaryRedirect(str(destination.make_url(request.path)))

        fake = FakeComet()
        monkeypatch.setattr(fake, route, redirect)
        async with test_utils.TestServer(fake.app()) as origin:
            client = Comet(Endpoint(url=str(origin.make_url("/")), password="secret"))
            try:
                with pytest.raises(
                    CometError, match="redirect.*No hardware action sent"
                ):
                    async with client.operation(mutation=True):
                        await client.keys(["KeyA"], 25)
            finally:
                await client.close()
    assert fake.logins == (1 if route == "ws" else 0)
    assert other.logins == 0 and not other.events

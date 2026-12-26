import json

import pytest

from comet_kvm.config import Endpoint, load_config


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8080/",
        "https://[::1]",
        "https://127.1",
        "https://127。0。0。1",  # IDNA maps these separators to dots.
    ],
)
def test_address_requires_a_url_hostname(tmp_path, url):
    target = {"url": url, "address": "other.invalid", "password": "secret"}
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"comets": {"lab": target}}))

    with pytest.raises(RuntimeError, match="address requires") as error:
        load_config(str(path))
    message = str(error.value)
    assert "comets.lab" in message
    assert all(value not in message for value in target.values())


@pytest.mark.parametrize(
    "url, address",
    [
        ("http://127.0.0.1:8080/", None),
        ("https://[::1]", None),
        ("https://comet.local", "127.0.0.1"),
        ("https://comet.local:8443/", "::1"),
        ("https://comet.local", "other.invalid"),
    ],
)
def test_direct_connections_and_hostname_overrides(url, address):
    endpoint = Endpoint(url=url, address=address, password="secret")
    assert endpoint.url == url.rstrip("/")
    assert endpoint.address == address


def test_equivalent_origins_share_one_input_turn():
    endpoint = Endpoint(url="https://Comet.Local:443/", password="secret")
    assert endpoint.url == "https://comet.local"


@pytest.mark.parametrize("address", ["", " ", "https://other.invalid", "host:443"])
def test_address_must_be_a_bare_host(address):
    with pytest.raises(ValueError, match="address must") as error:
        Endpoint(url="https://comet.local", address=address, password="secret")
    assert "secret" not in str(error.value)


@pytest.mark.parametrize(
    "url",
    [
        "https://[private]",
        "https://private:0",
        "https://private:bad-port",
        "https://private:secret@comet.local",
        "https://private\x00.example",
        "https://private/path/..",
        "https://private?",
        "https://private#",
    ],
)
def test_invalid_origin_errors_hide_values(url):
    with pytest.raises(ValueError, match="url must") as error:
        Endpoint(url=url, password="secret")
    assert "private" not in str(error.value)
    assert "secret" not in str(error.value)


@pytest.mark.parametrize("option", [{"cert_sha256": "ab" * 32}, {"ca_file": "ca.crt"}])
def test_plain_http_does_not_silently_ignore_trust_settings(option):
    with pytest.raises(ValueError, match="HTTPS"):
        Endpoint(url="http://lab.invalid", password="secret", **option)


@pytest.mark.parametrize(
    "option",
    [
        {"cert_sha256": "ab" * 32, "ca_file": "ca.crt"},
        {"cert_sha256": "ab" * 31},
        {"cert_sha256": "ab:" + "ab" * 31},
        {"cert_sha256": "xy" * 32},
        {"keymap": "../en-us"},
        {"keymap": ""},
    ],
)
def test_invalid_trust_or_keymap(option):
    with pytest.raises(ValueError):
        Endpoint(url="https://lab.invalid", password="secret", **option)

"""Local endpoints and credentials; never exposed through MCP."""

import asyncio
import json
import os
import re
import ssl
from pathlib import Path
from typing import Annotated

import aiohttp
from aiohttp.helpers import is_ip_address
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    model_validator,
)
from yarl import URL

from . import CometError

# Comet keymaps are firmware filenames, including bepo and en-us-altgr-intl.
Keymap = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")]


class Endpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    url: str
    address: str | None = None
    username: str = "admin"
    password: SecretStr | None = None
    password_command: list[str] | None = Field(default=None, min_length=1)
    ca_file: str | None = Field(default=None, min_length=1)
    cert_sha256: str | None = None
    keymap: Keymap = "en-us"

    @model_validator(mode="after")
    def validate_endpoint(self):
        # Check the literal origin before yarl normalizes paths and empty queries.
        if not self.url.isprintable() or not re.fullmatch(
            r"https?://[^/?#@\s]+/?", self.url, re.IGNORECASE
        ):
            raise ValueError(
                "url must be an HTTP(S) origin without credentials or a path"
            )
        try:
            origin = URL(self.url)
            if not origin.raw_host or origin.explicit_port == 0:
                raise ValueError
        except ValueError:
            raise ValueError("url must be a valid HTTP(S) origin") from None
        if self.address is not None:
            # aiohttp bypasses the resolver for numeric hosts, ignoring address.
            if is_ip_address(origin.raw_host):
                raise ValueError("address requires a DNS hostname in url")
            try:
                if not URL.build(host=self.address).raw_host:
                    raise ValueError
            except ValueError:
                raise ValueError(
                    "address must be a hostname or IP without a port"
                ) from None
        if (self.password is None) == (self.password_command is None):
            raise ValueError("provide exactly one of password or password_command")
        if origin.scheme != "https" and (self.cert_sha256 is not None or self.ca_file):
            raise ValueError("ca_file and cert_sha256 require an HTTPS URL")
        if self.cert_sha256 is not None:
            if self.ca_file:
                raise ValueError("provide at most one of ca_file or cert_sha256")
            if not re.fullmatch(
                r"[0-9a-f]{64}|(?:[0-9a-f]{2}:){31}[0-9a-f]{2}",
                self.cert_sha256,
                re.IGNORECASE,
            ):
                raise ValueError(
                    "cert_sha256 must be 32 hex bytes, either contiguous or colon-separated"
                )
        # Use the same normalized origin for connections and the input lock.
        self.url = str(origin).rstrip("/")
        return self

    def tls_context(self) -> ssl.SSLContext | aiohttp.Fingerprint:
        if self.cert_sha256:
            return aiohttp.Fingerprint(bytes.fromhex(self.cert_sha256.replace(":", "")))
        return ssl.create_default_context(
            cafile=str(Path(self.ca_file).expanduser()) if self.ca_file else None
        )

    async def resolve_password(self):
        if self.password is not None:
            return self.password.get_secret_value()
        process = await asyncio.create_subprocess_exec(
            *self.password_command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(30):
                output, _ = await process.communicate()
            if process.returncode or not output:
                raise CometError("Password command failed or returned no password")
            return output.removesuffix(b"\n").decode("utf-8")
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()


class Configuration(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    comets: dict[str, Endpoint]


def load_config(path: str | None = None) -> Configuration:
    default = "~/.config/comet-kvm/config.json"
    path = path or os.environ.get("COMET_KVM_CONFIG", default)
    try:
        return Configuration.model_validate(
            json.loads(Path(path).expanduser().read_text())
        )
    except ValidationError as error:
        # Report locations and reasons only; input values can include passwords.
        problems = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'root'}: {e['msg']}"
            for e in error.errors(include_input=False, include_url=False)
        )
        raise RuntimeError(f"Invalid Comet configuration: {problems}") from None
    except FileNotFoundError:
        location = (
            default if path == default else "the --config or COMET_KVM_CONFIG path"
        )
        raise RuntimeError(
            f"No Comet configuration found at {location}. "
            "Create it from config.example.json, then retry list_comets."
        ) from None
    except (OSError, ValueError):
        raise RuntimeError(
            "Cannot load Comet configuration; check its path and config.example.json"
        ) from None

"""Hash-checked model downloads. Redirects stay inside the model allowlist, one hop at a time."""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from quantora_engine.core.errors import ProviderError
from quantora_engine.models.errors import ChecksumMismatch
from quantora_engine.net.gateway import HostNotAllowed

if TYPE_CHECKING:
    from quantora_engine.net.gateway import EgressGateway

_MAX_REDIRECTS = 5
_REDIRECTS = {301, 302, 303, 307, 308}
_CHUNK = 1024 * 1024


def _seed_hash(path: Path | None) -> Any:
    """Hash an existing partial in chunks so a resume does not load the file at once."""
    digest = hashlib.sha256()
    if path is not None and path.is_file():
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(_CHUNK), b""):
                digest.update(chunk)
    return digest


async def stream_download(
    gateway: EgressGateway,
    url: str,
    dest: Path,
    *,
    expected_sha256: str,
    expected_bytes: int,
    provider: str,
    on_progress: Callable[[int, int], None] | None,
    _restarted: bool = False,
) -> None:
    current = url
    client = gateway._http()
    for hop in range(_MAX_REDIRECTS + 1):
        parsed = httpx.URL(current)
        gateway._check_model(parsed, provider)
        offset = dest.stat().st_size if dest.is_file() else 0
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        started = time.monotonic()
        request = client.stream("GET", current, headers=headers, follow_redirects=False)
        host = (parsed.host or "").lower()
        path = parsed.path or "/"
        async with request as response:
            status = response.status_code
            if status in _REDIRECTS:
                gateway._audit(
                    "GET", host, path, provider, _ms(started), status=status, bytes=0, hop=hop
                )
                location = response.headers.get("location")
                if not location or hop == _MAX_REDIRECTS:
                    gateway._refuse(
                        "GET",
                        host,
                        path,
                        provider,
                        HostNotAllowed(host),
                    )
                current = str(parsed.join(location))
                continue
            ranged = _range_matches(response.headers.get("content-range"), offset)
            if status == 206 and offset and ranged:
                mode = "ab"
                resume_from = offset
            elif status == 200:
                mode = "wb"
                resume_from = 0
            else:
                gateway._audit(
                    "GET", host, path, provider, _ms(started), status=status, bytes=0, hop=hop
                )
                if offset and not _restarted:
                    dest.unlink(missing_ok=True)
                    await stream_download(
                        gateway,
                        url,
                        dest,
                        expected_sha256=expected_sha256,
                        expected_bytes=expected_bytes,
                        provider=provider,
                        on_progress=on_progress,
                        _restarted=True,
                    )
                    return
                raise ProviderError(
                    "provider.network_error",
                    f"The download from {provider} failed ({status}).",
                    "Try the install again.",
                )
            prior = dest if mode == "ab" else None
            digest = await asyncio.to_thread(_seed_hash, prior)
            dest.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            position = resume_from
            with dest.open(mode) as handle:
                async for chunk in response.aiter_bytes():
                    if position + len(chunk) > expected_bytes:
                        handle.close()
                        dest.unlink(missing_ok=True)
                        raise ChecksumMismatch(
                            "The download was larger than the pinned file.",
                            "Nothing was kept. Try the install again.",
                        )
                    handle.write(chunk)
                    digest.update(chunk)
                    written += len(chunk)
                    position += len(chunk)
                    if on_progress is not None:
                        on_progress(position, expected_bytes)
            gateway._audit(
                "GET", host, path, provider, _ms(started), status=status, bytes=written, hop=hop
            )
        if digest.hexdigest() != expected_sha256:
            dest.unlink(missing_ok=True)
            raise ChecksumMismatch(
                "The downloaded file did not match its pinned checksum.",
                "Nothing was installed. Try the download again.",
            )
        return


def _ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def _range_matches(header: str | None, offset: int) -> bool:
    if not header or not header.startswith("bytes "):
        return False
    start = header.removeprefix("bytes ").split("/", 1)[0].split("-", 1)[0]
    return start.isdigit() and int(start) == offset

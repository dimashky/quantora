"""Hash-checked model downloads. Redirects stay inside the model allowlist, one hop at a time."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import httpx

from quantora_engine.core.errors import ProviderError
from quantora_engine.models.errors import ChecksumMismatch
from quantora_engine.net.gateway import HostNotAllowed

if TYPE_CHECKING:
    from quantora_engine.net.gateway import EgressGateway

_MAX_REDIRECTS = 5
_REDIRECTS = {301, 302, 303, 307, 308}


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
        async with request as response:
            ms = round((time.monotonic() - started) * 1000)
            status = response.status_code
            gateway._audit(
                "GET",
                (parsed.host or "").lower(),
                parsed.path or "/",
                provider,
                ms,
                status=status,
                bytes=offset,
                hop=hop,
            )
            if status in _REDIRECTS:
                location = response.headers.get("location")
                if not location or hop == _MAX_REDIRECTS:
                    gateway._refuse(
                        "GET",
                        (parsed.host or "").lower(),
                        parsed.path or "/",
                        provider,
                        HostNotAllowed((parsed.host or "").lower()),
                    )
                current = str(parsed.join(location))
                continue
            ranged = _range_matches(response.headers.get("content-range"), offset)
            if status == 206 and offset and ranged:
                mode = "ab"
            elif status == 200:
                offset = 0
                mode = "wb"
            else:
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
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open(mode) as handle:
                async for chunk in response.aiter_bytes():
                    handle.write(chunk)
                    offset += len(chunk)
                    if on_progress is not None:
                        on_progress(offset, expected_bytes)
        digest = hashlib.sha256(dest.read_bytes()).hexdigest()
        if digest != expected_sha256:
            dest.unlink(missing_ok=True)
            raise ChecksumMismatch(
                "The downloaded file did not match its pinned checksum.",
                "Nothing was installed. Try the download again.",
            )
        return


def _range_matches(header: str | None, offset: int) -> bool:
    if not header or not header.startswith("bytes "):
        return False
    start = header.removeprefix("bytes ").split("/", 1)[0].split("-", 1)[0]
    return start.isdigit() and int(start) == offset

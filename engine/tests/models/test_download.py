"""Model downloads follow redirects only inside the two observed hosts."""

import hashlib
from pathlib import Path

import httpx
import pytest
import respx

from quantora_engine.net.gateway import (
    BlockedByNetworkMode,
    EgressGateway,
    HostNotAllowed,
    NetworkMode,
)
from quantora_engine.store.sqlite import DEFAULT_MIGRATIONS, AppDB

URL = (
    "https://huggingface.co/org/model/resolve/"
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/model.safetensors"
)
CDN = "https://us.aws.cdn.hf.co/file"
BODY = b"weight-bytes"
DIGEST = hashlib.sha256(BODY).hexdigest()


@pytest.fixture
def db(tmp_path: Path) -> AppDB:
    return AppDB.open(tmp_path / "app.sqlite", DEFAULT_MIGRATIONS)


def _gateway(db: AppDB, mode: NetworkMode = NetworkMode.SYNC) -> EgressGateway:
    return EgressGateway(db, lambda: mode)


async def test_request_refuses_model_host(db: AppDB) -> None:
    gateway = _gateway(db)
    with pytest.raises(HostNotAllowed):
        await gateway.request("GET", "https://huggingface.co/org/model", provider="binance")


async def test_download_refuses_provider_host(db: AppDB, tmp_path: Path) -> None:
    gateway = _gateway(db)
    with pytest.raises(HostNotAllowed):
        await gateway.download(
            "https://api.binance.com/api/v3/klines",
            tmp_path / "x.bin",
            expected_sha256=DIGEST,
            expected_bytes=1,
            provider="huggingface",
        )


@respx.mock
async def test_download_follows_redirect_only_inside_model_hosts(db: AppDB, tmp_path: Path) -> None:
    respx.get(URL).mock(return_value=httpx.Response(302, headers={"location": CDN}))
    respx.get(CDN).mock(return_value=httpx.Response(200, content=BODY))
    dest = tmp_path / "model.safetensors"
    await _gateway(db).download(
        URL, dest, expected_sha256=DIGEST, expected_bytes=len(BODY), provider="huggingface"
    )
    assert dest.read_bytes() == BODY


@respx.mock
async def test_download_refuses_unlisted_redirect_and_audits_egress_blocked(
    db: AppDB, tmp_path: Path
) -> None:
    respx.get(URL).mock(
        return_value=httpx.Response(302, headers={"location": "https://evil.example/file"})
    )
    with pytest.raises(HostNotAllowed):
        await _gateway(db).download(
            URL,
            tmp_path / "model.safetensors",
            expected_sha256=DIGEST,
            expected_bytes=len(BODY),
            provider="huggingface",
        )
    rows = db.execute("SELECT kind, target FROM audit_log WHERE kind = 'egress_blocked'")
    assert rows
    assert rows[-1]["target"] == "evil.example"


async def test_download_refuses_http_port_and_userinfo(db: AppDB, tmp_path: Path) -> None:
    gateway = _gateway(db)
    dest = tmp_path / "x.bin"
    for url in (
        "http://huggingface.co/file",
        "https://huggingface.co:8443/file",
        "https://user:pass@huggingface.co/file",
    ):
        with pytest.raises(HostNotAllowed):
            await gateway.download(
                url, dest, expected_sha256=DIGEST, expected_bytes=1, provider="huggingface"
            )


@respx.mock
async def test_download_range_resume(db: AppDB, tmp_path: Path) -> None:
    dest = tmp_path / "model.safetensors"
    dest.write_bytes(BODY[:6])

    def head(request: httpx.Request) -> httpx.Response:
        assert request.headers["range"] == "bytes=6-"
        return httpx.Response(
            206,
            content=BODY[6:],
            headers={"content-range": f"bytes 6-{len(BODY) - 1}/{len(BODY)}"},
        )

    respx.get(URL).mock(side_effect=head)
    await _gateway(db).download(
        URL, dest, expected_sha256=DIGEST, expected_bytes=len(BODY), provider="huggingface"
    )
    assert dest.read_bytes() == BODY


@respx.mock
async def test_download_hash_mismatch_deletes_file(db: AppDB, tmp_path: Path) -> None:
    from quantora_engine.models.errors import ChecksumMismatch

    respx.get(URL).mock(return_value=httpx.Response(200, content=b"nope"))
    dest = tmp_path / "model.safetensors"
    with pytest.raises(ChecksumMismatch):
        await _gateway(db).download(
            URL, dest, expected_sha256=DIGEST, expected_bytes=4, provider="huggingface"
        )
    assert not dest.exists()


@respx.mock
async def test_download_audit_has_host_bytes_hop_and_no_query(db: AppDB, tmp_path: Path) -> None:
    respx.get(URL).mock(
        return_value=httpx.Response(302, headers={"location": CDN + "?sig=secret-token"})
    )
    respx.get(CDN).mock(return_value=httpx.Response(200, content=BODY))
    await _gateway(db).download(
        URL + "?unused=1",
        tmp_path / "model.safetensors",
        expected_sha256=DIGEST,
        expected_bytes=len(BODY),
        provider="huggingface",
    )
    rows = db.execute("SELECT detail FROM audit_log WHERE kind = 'egress'")
    blob = " ".join(row["detail"] for row in rows)
    assert "huggingface.co" in blob and "us.aws.cdn.hf.co" in blob
    assert '"hop"' in blob and '"bytes"' in blob
    import json

    hops = [json.loads(row["detail"]) for row in rows]
    written = [hop["bytes"] for hop in hops if hop["status"] == 200]
    assert written == [len(BODY)]
    assert "secret-token" not in blob
    assert "unused" not in blob
    assert "location" not in blob.lower()


@respx.mock
async def test_download_stops_when_body_exceeds_the_pin(db: AppDB, tmp_path: Path) -> None:
    from quantora_engine.models.errors import ChecksumMismatch

    body = b"0123456789abcdef"
    digest = hashlib.sha256(body).hexdigest()
    respx.get(URL).mock(return_value=httpx.Response(200, content=body))
    dest = tmp_path / "model.safetensors"
    with pytest.raises(ChecksumMismatch):
        await _gateway(db).download(
            URL, dest, expected_sha256=digest, expected_bytes=4, provider="huggingface"
        )
    assert not dest.exists()


async def test_download_offline_is_blocked(db: AppDB, tmp_path: Path) -> None:
    gateway = _gateway(db, NetworkMode.OFFLINE)
    with pytest.raises(BlockedByNetworkMode):
        await gateway.download(
            URL,
            tmp_path / "x.bin",
            expected_sha256=DIGEST,
            expected_bytes=1,
            provider="huggingface",
        )

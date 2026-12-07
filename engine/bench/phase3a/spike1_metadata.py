"""Spike 1a: commit pins, file sizes, SHA-256, and redirect hosts. No weight bodies."""

from __future__ import annotations

import hashlib
import json
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from common import machine_info, refuse_real_data_dir

_UA = "quantora-spike/1"
_MAX_HOPS = 5
_REPOS = (
    ("NeoQuasar/Kronos-base", "model"),
    ("NeoQuasar/Kronos-Tokenizer-base", "tokenizer"),
)
_CODE_API = "https://api.github.com/repos/shiyu-coder/Kronos/commits/master"
_RESULTS = Path(__file__).resolve().parents[1] / "results" / "phase3a" / "spike1_metadata.json"


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def _open(req: urllib.request.Request, *, follow: bool):
    handlers: list[urllib.request.BaseHandler] = [
        urllib.request.HTTPSHandler(context=_ssl_context())
    ]
    if not follow:

        class _Stop(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
                raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)

        handlers.append(_Stop())
    opener = urllib.request.build_opener(*handlers)
    return opener.open(req, timeout=60)


def _get_json(url: str) -> object:
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with _open(req, follow=True) as response:
        return json.load(response)


def _sha256_bytes(url: str) -> tuple[int, str]:
    """Hash a small metadata file. Callers must not point this at a weight."""
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with _open(req, follow=True) as response:
        body = response.read()
    if len(body) > 1_000_000:
        raise RuntimeError(f"refusing to hash a body larger than 1 MB from {urlsplit(url).path}")
    return len(body), hashlib.sha256(body).hexdigest()


def redirect_hosts(url: str) -> list[str]:
    """Hosts of each hop. Query strings are dropped. The body is never read."""
    hosts: list[str] = []
    current = url
    for _ in range(_MAX_HOPS + 1):
        host = urlsplit(current).hostname
        if host is None:
            raise RuntimeError(f"URL has no host: {urlsplit(current).path}")
        if host not in hosts:
            hosts.append(host)
        req = urllib.request.Request(current, method="HEAD", headers={"User-Agent": _UA})
        try:
            with _open(req, follow=False) as response:
                status = response.status
                location = response.headers.get("Location")
        except urllib.error.HTTPError as exc:
            status = exc.code
            location = exc.headers.get("Location") if exc.headers else None
        if status not in (301, 302, 303, 307, 308) or not location:
            return hosts
        # The next hop needs the signed query. Only the hostname is recorded.
        current = urljoin(current, location)
    raise RuntimeError("redirect chain exceeded 5 hops")


def collect() -> dict[str, object]:
    refuse_real_data_dir()
    code = _get_json(_CODE_API)
    assert isinstance(code, dict)
    repos: list[dict[str, object]] = []
    hosts: set[str] = set()
    for repo_id, role in _REPOS:
        info = _get_json(f"https://huggingface.co/api/models/{repo_id}")
        assert isinstance(info, dict)
        revision = str(info["sha"])
        tree = _get_json(f"https://huggingface.co/api/models/{repo_id}/tree/{revision}")
        assert isinstance(tree, list)
        files: list[dict[str, object]] = []
        for item in tree:
            assert isinstance(item, dict)
            path = str(item["path"])
            if path not in ("config.json", "model.safetensors"):
                continue
            lfs = item.get("lfs") if isinstance(item.get("lfs"), dict) else None
            if lfs is not None:
                digest = str(lfs["oid"])
                size = int(lfs["size"])
            else:
                raw = f"https://huggingface.co/{repo_id}/resolve/{revision}/{path}"
                size, digest = _sha256_bytes(raw)
            resolve = f"https://huggingface.co/{repo_id}/resolve/{revision}/{path}"
            chain = redirect_hosts(resolve)
            hosts.update(chain)
            files.append({"path": path, "sha256": digest, "bytes": size, "hosts": chain})
        repos.append({"role": role, "repo_id": repo_id, "revision": revision, "files": files})
    return {
        "spike": 1,
        "part": "metadata",
        "machine": machine_info(),
        "code": {
            "repo": "shiyu-coder/Kronos",
            "commit": code["sha"],
        },
        "weights": repos,
        "redirect_hosts": sorted(hosts),
        "weight_suffixes": [".json", ".safetensors"],
    }


def main() -> int:
    payload = collect()
    _RESULTS.parent.mkdir(parents=True, exist_ok=True)
    _RESULTS.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    hosts = payload["redirect_hosts"]
    assert isinstance(hosts, list)
    print(f"wrote {_RESULTS}")
    print("hosts", " ".join(str(host) for host in hosts))
    return 0


if __name__ == "__main__":
    sys.exit(main())

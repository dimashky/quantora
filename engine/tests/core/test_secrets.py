import pytest

from quantora_engine.core.secrets import SecretStore


def test_openai_key_validation() -> None:
    store = SecretStore()
    store.set("openai.api_key", "sk-test-0123456789")
    assert store.get("openai.api_key") == "sk-test-0123456789"
    for bad in ("", "sk with space", "sk\nnewline"):
        with pytest.raises(ValueError) as err:
            store.set("openai.api_key", bad)
        assert bad.strip() == "" or bad not in str(err.value)  # never echoes the value


def test_chatgpt_names_are_known_and_unknown_refused() -> None:
    store = SecretStore()
    for name in ("chatgpt.access_token", "chatgpt.refresh_token", "chatgpt.account_id"):
        store.set(name, "value-123456")
    with pytest.raises(ValueError):
        store.set("openai.other", "x")
    assert len(store.values()) == 3


def test_record_secret_change_audits_name_only(ctx: object) -> None:
    from quantora_engine.context import EngineContext

    assert isinstance(ctx, EngineContext)
    ctx.record_secret_change("openai.api_key", removed=False)
    rows = [dict(r) for r in ctx.app_db.execute("SELECT * FROM audit_log")]
    blob = str(rows)
    assert "openai.api_key" in blob

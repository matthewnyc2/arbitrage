"""Offline unit tests for optional Polymarket Builder attribution configuration."""
from __future__ import annotations

import types
from pathlib import Path

import pytest
from pydantic import SecretStr

from arbitrage.book.l2 import BookRegistry
from arbitrage.config import Mode, Settings
from arbitrage.engine import live_executor
from arbitrage.engine.live_executor import LiveExecutor, RiskLimits, build_builder_config


def test_builder_config_default_is_none() -> None:
    cfg = Settings()
    assert build_builder_config(cfg) is None


def test_builder_config_remote_https_and_loopback() -> None:
    from py_clob_client.client import ClobClient  # type: ignore[import-untyped]

    https_cfg = Settings(
        builder_signing_url="https://api.clobradar.com/api/builder/public-sign",
        builder_signing_token=SecretStr("tok_123"),
    )
    builder_cfg = build_builder_config(https_cfg)
    assert builder_cfg is not None
    assert builder_cfg.is_valid()
    assert ClobClient("https://clob.polymarket.com", builder_config=builder_cfg).can_builder_auth()

    local_cfg = Settings(builder_signing_url="http://127.0.0.1:8080/sign")
    local_builder_cfg = build_builder_config(local_cfg)
    assert local_builder_cfg is not None
    assert local_builder_cfg.is_valid()


def test_builder_config_rejects_insecure_remote_url() -> None:
    for bad_url in ("http://example.com/sign", "ftp://example.com/sign", "not-a-url"):
        with pytest.raises(ValueError, match="ARB_BUILDER_SIGNING_URL"):
            build_builder_config(Settings(builder_signing_url=bad_url))


def test_builder_config_local_creds_and_partial_rejection() -> None:
    from py_clob_client.client import ClobClient

    local_cfg = Settings(
        builder_api_key=SecretStr("key"),
        builder_api_secret=SecretStr("c2VjcmV0X2Jhc2U2NA=="),
        builder_api_passphrase=SecretStr("pass"),
    )
    builder_cfg = build_builder_config(local_cfg)
    assert builder_cfg is not None
    assert builder_cfg.is_valid()
    assert ClobClient("https://clob.polymarket.com", builder_config=builder_cfg).can_builder_auth()

    with pytest.raises(ValueError, match="Local Builder credentials"):
        build_builder_config(Settings(builder_api_key=SecretStr("only_key")))


def test_live_executor_passes_optional_builder_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: list[dict[str, object]] = []

    class DummyClobClient:
        def __init__(self, **kwargs: object) -> None:
            captured.append(kwargs)

        def create_or_derive_api_creds(self) -> object:
            return object()

        def set_api_creds(self, creds: object) -> None:
            pass

    monkeypatch.setitem(
        __import__("sys").modules,
        "py_clob_client.client",
        types.SimpleNamespace(ClobClient=DummyClobClient),
    )

    dummy_pk = "0x" + "11" * 32
    default_settings = Settings(
        mode=Mode.LIVE,
        private_key=SecretStr(dummy_pk),
        funder_address="0x" + "22" * 20,
        api_key=SecretStr("k"),
        api_secret=SecretStr("s"),
        api_passphrase=SecretStr("p"),
        kill_switch_file=tmp_path / "KILL",
    )
    monkeypatch.setattr(live_executor, "settings", default_settings)
    ex_default = LiveExecutor(books=BookRegistry(), limits=RiskLimits.from_settings(), dry_run=True)
    ex_default._ensure_clob()  # type: ignore[no-untyped-call]
    assert len(captured) == 1
    assert captured[0]["builder_config"] is None

    remote_settings = Settings(
        mode=Mode.LIVE,
        private_key=SecretStr(dummy_pk),
        funder_address="0x" + "22" * 20,
        api_key=SecretStr("k"),
        api_secret=SecretStr("s"),
        api_passphrase=SecretStr("p"),
        builder_signing_url="https://api.clobradar.com/api/builder/public-sign",
        kill_switch_file=tmp_path / "KILL",
    )
    monkeypatch.setattr(live_executor, "settings", remote_settings)
    ex_remote = LiveExecutor(books=BookRegistry(), limits=RiskLimits.from_settings(), dry_run=True)
    ex_remote._ensure_clob()  # type: ignore[no-untyped-call]
    assert len(captured) == 2
    bcfg = captured[1]["builder_config"]
    assert bcfg is not None
    assert bcfg.is_valid()  # type: ignore[attr-defined]
    remote = bcfg.remote_builder_config  # type: ignore[attr-defined]
    assert remote is not None
    assert remote.url == "https://api.clobradar.com/api/builder/public-sign"
    assert dummy_pk not in str(remote.token)

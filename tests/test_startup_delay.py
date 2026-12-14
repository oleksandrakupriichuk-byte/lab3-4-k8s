import asyncio
from unittest.mock import AsyncMock

import app.main as main_module
from app.config import Settings


def test_settings_startup_delay_s_defaults_to_zero(monkeypatch):
    monkeypatch.delenv("STARTUP_DELAY_S", raising=False)
    settings = Settings()
    assert settings.startup_delay_s == 0


def test_startup_delay_sleeps_configured_seconds(monkeypatch):
    monkeypatch.setattr(main_module, "get_settings", lambda: Settings(startup_delay_s=15))
    sleep_mock = AsyncMock()
    monkeypatch.setattr(main_module.asyncio, "sleep", sleep_mock)
    asyncio.run(main_module._startup_delay())
    sleep_mock.assert_awaited_once_with(15)


def test_startup_delay_skips_sleep_when_zero(monkeypatch):
    monkeypatch.setattr(main_module, "get_settings", lambda: Settings(startup_delay_s=0))
    sleep_mock = AsyncMock()
    monkeypatch.setattr(main_module.asyncio, "sleep", sleep_mock)
    asyncio.run(main_module._startup_delay())
    sleep_mock.assert_not_awaited()

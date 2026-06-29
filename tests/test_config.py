from pmct.config import Settings


def test_defaults_are_paper_and_safe():
    s = Settings(_env_file=None)
    assert s.mode == "paper"
    assert s.max_per_trade_usdc > 0
    assert s.max_daily_usdc >= s.max_per_trade_usdc
    assert s.default_copy_usdc > 0


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("PMCT_MODE", "live")
    monkeypatch.setenv("PMCT_DEFAULT_COPY_USDC", "25")
    s = Settings(_env_file=None)
    assert s.mode == "live"
    assert s.default_copy_usdc == 25.0


def test_mode_is_validated(monkeypatch):
    monkeypatch.setenv("PMCT_MODE", "bogus")
    import pytest
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        Settings(_env_file=None)

import pytest

from control_assistant.config import ConfigError, load_config
from tests.conftest import ROOT


def test_region_from_env_overrides_file(cfg):
    assert cfg.aws.region == "us-west-2"
    assert cfg.aws.region_source == "env:AWS_REGION"


def test_region_falls_back_to_file():
    cfg = load_config(ROOT / "config.example.toml", environ={})
    assert cfg.aws.region == "us-east-1" and cfg.aws.region_source == "config"


def test_models_and_paths(cfg):
    assert set(cfg.comparison_models) == {"claude_sonnet", "nova_2_lite"}
    assert cfg.prompts_file.is_file()
    assert cfg.agent.system_prompt_file.is_file()
    assert cfg.tool.control_status_spec_file.is_file()


def test_cost_estimate(cfg):
    m = cfg.model("claude_sonnet")
    assert m.estimate_cost(1_000_000, 0) == pytest.approx(m.price_input_per_mtok)
    assert m.estimate_cost(1000, 1000) == pytest.approx((m.price_input_per_mtok + m.price_output_per_mtok) / 1000)


def test_rejects_credentials_in_config(tmp_path):
    text = (ROOT / "config.example.toml").read_text().replace(
        "[aws]", '[aws]\naws_secret_access_key = "nope"')
    p = tmp_path / "c.toml"
    p.write_text(text)
    with pytest.raises(ConfigError, match="Credential-like key"):
        load_config(p, environ={})


def test_missing_region(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text((ROOT / "config.example.toml").read_text().replace('region = "us-east-1"', ""))
    with pytest.raises(ConfigError, match="No Region"):
        load_config(p, environ={})


def test_unknown_model_key(cfg):
    with pytest.raises(ConfigError, match="Unknown model key"):
        cfg.model("does_not_exist")

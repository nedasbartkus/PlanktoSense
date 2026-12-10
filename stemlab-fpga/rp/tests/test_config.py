import pytest

from stemlab_fpga.config import load_config


def test_config_defaults_and_environment_overrides(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STEMLAB_FPGA_BROKER_HOST", "broker.local")
    monkeypatch.setenv("STEMLAB_FPGA_PUBLISH_RATE_HZ", "4.5")
    monkeypatch.setenv("STEMLAB_FPGA_AVERAGING_COUNT", "8")

    config = load_config()

    assert config["broker"]["host"] == "broker.local"
    assert config["publisher"]["publish_rate_hz"] == 4.5
    assert config["preprocessing"]["averaging_count"] == 8
    assert config["preprocessing"]["pixel_bin"] == 1


def test_config_rejects_invalid_environment_values(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STEMLAB_FPGA_QOS", "3")
    with pytest.raises(ValueError, match="qos"):
        load_config()


def test_config_rejects_missing_explicit_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_config(str(tmp_path / "missing.yaml"))

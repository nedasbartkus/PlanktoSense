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


def test_led_control_configuration_requires_device_and_four_current_setpoints(tmp_path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "led_control:\n"
        "  enabled: true\n"
        "  i2c_device: /dev/i2c-3\n"
        "  address: 0x2C\n"
        "  currents_ma: {1: 10, 2: 12, 3: 14, 4: 16}\n",
        encoding="utf-8",
    )

    config = load_config(str(config_path))

    assert config["led_control"]["address"] == 0x2C
    assert config["led_control"]["currents_ma"] == {
        1: 10.0,
        2: 12.0,
        3: 14.0,
        4: 16.0,
    }


def test_led_control_rejects_missing_current_configuration(tmp_path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "led_control:\n"
        "  enabled: true\n"
        "  i2c_device: /dev/i2c-3\n"
        "  currents_ma: {1: 10, 2: 12, 3: 14}\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="channels 1, 2, 3 and 4"):
        load_config(str(config_path))

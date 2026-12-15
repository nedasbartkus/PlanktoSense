# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import tomllib

import pytest

from spectrometer.config import (
    GB,
    SpectrometerConfig,
    default_config_file,
    from_toml_dict,
    load_config,
)


def test_shipped_toml_matches_builtin_defaults():
    path = default_config_file()
    assert path is not None and path.name == "spectrometer.default.toml"
    with open(path, "rb") as f:
        assert from_toml_dict(tomllib.load(f)) == SpectrometerConfig()


def test_defaults():
    cfg = SpectrometerConfig()
    assert cfg.methods == ("fluorescence",)
    seq = cfg.measurement_sequence()
    assert [p.name for p in seq.phases] == [
        "dark",
        "sample",
        "sample_620",
        "sample_645",
        "sample_660",
    ]
    assert [p.light_channel for p in seq.phases] == [0, 1, 2, 3, 4]
    assert all(p.integration_time_us == 10_000 for p in seq.phases)
    assert cfg.absorbance.placeholder  # placeholder coefficients by default
    assert cfg.fluorescence.excitation_reference is None


def test_both_merges_sequences():
    cfg = SpectrometerConfig(method="both")
    names = [p.name for p in cfg.measurement_sequence().phases]
    assert names == ["dark", "sample", "sample_620", "sample_645", "sample_660"]
    assert cfg.methods == ("fluorescence", "absorbance")


def test_env_overrides_file(tmp_path):
    toml = tmp_path / "s.toml"
    toml.write_text(
        "[acquisition]\nn_average = 7\nintegration_time_us = 2000\n"
        '[storage]\nstores = ["npz", "raw"]\n'
        "[retention]\nmax_gb = 0\n"
    )
    cfg = load_config(
        env={
            "SPECTROMETER_CONFIG": str(toml),
            "N_AVERAGE": "9",
            "CHLOROPHYLL_METHOD": "absorbance",
            "SPECTRUM_STORE": "npz, hdf5",
            "RETENTION_MIN_FREE_GB": "1.5",
            "PLANKTOSENSE_DATA_PATH": "/mnt/nvme",
            "CHLOROPHYLL_CALIBRATION": "/a.json,/b.json",
            "MEASURE_INTERVAL": "0",
        }
    )
    assert cfg.acquisition.n_average == 9  # env beats file
    assert cfg.integration_time_us == 2000  # file beats default
    assert cfg.method == "absorbance"
    assert cfg.storage.stores == ("npz", "hdf5")
    assert cfg.storage.spectra_dir == "/mnt/nvme/spectra"
    assert cfg.storage.retention.max_bytes is None  # 0 = no limit
    assert cfg.storage.retention.min_free_bytes == int(1.5 * GB)
    assert cfg.calibration.chlorophyll == ("/a.json", "/b.json")
    assert cfg.schedule.measure_interval_s == 0.0
    assert cfg.measurement_sequence().phases[0].integration_time_us == 2000


def test_validation():
    with pytest.raises(ValueError, match="unknown keys"):
        from_toml_dict({"acquisition": {"n_avg": 3}})
    with pytest.raises(ValueError, match="unknown keys"):
        from_toml_dict({"plotting": {}})
    with pytest.raises(ValueError, match="method"):
        SpectrometerConfig(method="magic")
    with pytest.raises(ValueError, match="unknown store"):
        from_toml_dict({"storage": {"stores": ["csv"]}})
    with pytest.raises(ValueError, match="duplicate"):
        from_toml_dict({"sequences": {"x": {"phases": [{"name": "a", "role": "dark"}] * 2}}})


def test_runtime_updates():
    cfg = SpectrometerConfig().with_updates(
        {
            "integration_time_us": 3000,
            "n_average": 20,
            "method": "both",
            "measure_interval": 5,
            "idle_mode": "live",
            "sequences": {
                "quick": {"phases": [{"name": "s", "role": "sample", "light_channel": 1}]}
            },
            "sequence": "quick",
        }
    )
    assert cfg.acquisition.n_average == 20 and cfg.schedule.idle_mode == "live"
    assert cfg.measurement_sequence().name == "quick"
    assert cfg.measurement_sequence().phases[0].integration_time_us == 3000
    assert cfg.to_dict()["sequence"] == "quick"
    with pytest.raises(ValueError):
        SpectrometerConfig().with_updates({"sequence": "nope"})
    with pytest.raises(ValueError):
        SpectrometerConfig().with_updates({"colour": "blue"})

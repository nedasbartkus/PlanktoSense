# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
from planktosense_common.testing import attach_fake_client, contract_violations

from bubbler.hal import MockBubbler
from bubbler.main import DAC_MAX_POWER, BubblerService, map_dac_to_value, map_value_to_dac


async def test_on_off():
    hal = MockBubbler()
    service = BubblerService(hal)
    client = attach_fake_client(service)
    await service.dispatch("actuator/bubbler", {"action": "on", "value": 0.5})
    assert hal.get_raw_value() == map_value_to_dac(0.5)
    assert client.payloads("status/bubbler")[-1] == {"status": "On", "value": 0.5}
    await service.dispatch("actuator/bubbler", {"action": "off"})
    assert hal.is_off()
    assert not contract_violations(service, client)


def test_mapping_roundtrip():
    assert map_value_to_dac(1.0) == DAC_MAX_POWER
    assert abs(map_dac_to_value(map_value_to_dac(0.6)) - 0.6) < 0.01

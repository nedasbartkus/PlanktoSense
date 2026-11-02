# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
from planktosense_common.testing import attach_fake_client, contract_violations

from classifier.hal import MockClassifier, RealClassifier
from classifier.main import ClassifierService


async def test_mock_prediction():
    service = ClassifierService(MockClassifier())
    client = attach_fake_client(service)
    await service.acquire_once()
    [data] = client.payloads("data/classifier")
    assert 0 <= data["values"]["confidence"] <= 1
    assert not contract_violations(service, client)


async def test_real_is_stub():
    service = ClassifierService(RealClassifier())
    client = attach_fake_client(service)
    await service._acquire_loop()  # returns after publishing the error status
    assert client.payloads("status/classifier")[-1]["status"] == "error"

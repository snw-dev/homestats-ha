"""Tests against a real Home Assistant core.

Kept apart from tests/, which stubs the homeassistant modules. Needs Linux:
`pip install -r tests_ha/requirements.txt`, then
`python -m pytest -q -o asyncio_mode=auto tests_ha` from the repo root.
"""
import pytest


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    yield

"""Shared test fixtures.

Every test runs with the SDK's keyring-backed session reported as empty, so no test can read or
modify the real keyring entries of the machine running the suite. Tests that need a session
patch `itl_controlplane_sdk.auth.client.access_token` themselves.
"""

import pytest
from itl_controlplane_sdk.auth import session


@pytest.fixture(autouse=True)
def no_keyring_session(monkeypatch):
    """Make every keyring session lookup behave as 'not logged in'."""

    def _no_session(*_args, **_kwargs):
        raise RuntimeError("no keyring session (test isolation)")

    monkeypatch.setattr(session, "load", _no_session)
    monkeypatch.setattr(session, "get_token", _no_session)

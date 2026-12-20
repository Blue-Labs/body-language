"""Local-only fake identity provider for HUD login and rendering tests."""

from pydantic import BaseModel

FAKE_IDP_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "testserver"})


class FakeIdpAccount(BaseModel):
    """A canned local account the fake IdP can sign in."""

    email: str
    display_name: str
    is_app_owner: bool = False


FAKE_IDP_ACCOUNTS: tuple[FakeIdpAccount, ...] = (
    FakeIdpAccount(
        email="david.ford@blue-labs.org",
        display_name="David",
        is_app_owner=True,
    ),
    FakeIdpAccount(
        email="tester@localhost.invalid",
        display_name="Local Tester",
        is_app_owner=False,
    ),
)


def fake_idp_request_allowed(enabled: bool, hostname: str | None) -> bool:
    """Allows the fake IdP only when it is enabled and the request is local."""
    if not enabled:
        return False
    host = (hostname or "").split("%", 1)[0].strip().lower()
    return host in FAKE_IDP_HOSTS


def fake_idp_account(email: str) -> FakeIdpAccount | None:
    """Returns the canned account for a local test email, if it exists."""
    needle = email.strip().lower()
    for account in FAKE_IDP_ACCOUNTS:
        if account.email == needle:
            return account
    return None

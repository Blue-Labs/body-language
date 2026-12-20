"""WebAuthn / FIDO2 Passkey registration and authentication ceremony helpers."""

import base64
import os
from dataclasses import dataclass
from uuid import UUID

from pydantic import BaseModel


class PasskeyChallenge(BaseModel):
    """Challenge state stored for WebAuthn registration or assertion."""

    challenge_b64: str
    rp_id: str
    rp_name: str = "Body Language"
    user_id: str
    user_name: str
    timeout_ms: int = 60000


@dataclass(slots=True)
class PasskeyService:
    """Generates WebAuthn Relying Party challenges for `bodylanguage.blue-labs.org`."""

    rp_id: str = "bodylanguage.blue-labs.org"
    rp_name: str = "Body Language"

    def create_challenge(self, user_id: UUID, email: str) -> PasskeyChallenge:
        raw_challenge = os.urandom(32)
        challenge_b64 = base64.urlsafe_b64encode(raw_challenge).decode("ascii").rstrip("=")
        return PasskeyChallenge(
            challenge_b64=challenge_b64,
            rp_id=self.rp_id,
            rp_name=self.rp_name,
            user_id=str(user_id),
            user_name=email,
        )

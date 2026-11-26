"""Session custody fixture for model callbacks and frame delivery."""

from __future__ import annotations


class _OuterSession:
    """Fixture-only retained-role and egress boundary; never a production session."""

    def __init__(self):
        self.current = True
        self.delivery = True

    def require_callback_delegation_revision(self, **values):
        if not self.current:
            raise ValueError("private stale session")
        return 1

    def require_model_start_lifetime(self, identity):
        if not self.current:
            raise ValueError("private stale session")

    def model_effect_currentness(self, **values):
        return None if self.current else "authority_denied"

    def accept_callback_settlement(self, **values):
        return self.delivery and self.current

    def require_frame_delivery_currentness(self, moves):
        if not moves or not self.delivery or not self.current:
            raise ValueError("fixture destination disclosure denied")

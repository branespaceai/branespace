"""Single fixed Web Shell browser target for the first public release."""

from typing import Final

EXPECTED_SAFARI_PRODUCT: Final = "Safari"
EXPECTED_SAFARI_CHANNEL: Final = "stable"
EXPECTED_SAFARI_VERSION: Final = "27.0.1"
EXPECTED_SAFARI_BUILD: Final = "22625.1.29.11.28"
EXPECTED_SAFARI_BUNDLE_ID: Final = "com.apple.Safari"

__all__ = (
    "EXPECTED_SAFARI_BUILD",
    "EXPECTED_SAFARI_BUNDLE_ID",
    "EXPECTED_SAFARI_CHANNEL",
    "EXPECTED_SAFARI_PRODUCT",
    "EXPECTED_SAFARI_VERSION",
)

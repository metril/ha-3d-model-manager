"""Constants for the 3D Model Manager integration."""

from homeassistant.const import Platform

DOMAIN = "tdmm"
CONF_URL = "url"
CONF_API_KEY = "api_key"
CONF_VERIFY_SSL = "verify_ssl"
CONF_PRINTER_IDS = "printer_ids"
MANUFACTURER = "Bambu Lab"

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.CAMERA, Platform.IMAGE, Platform.SENSOR]
# Forwarded only when the API key has the ``control`` scope.
CONTROL_PLATFORMS: list[Platform] = [
    Platform.LIGHT,
    Platform.FAN,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.BUTTON,
]

# Default optimistic-hold time; the backend may override it via `echo_hold_s` (clamped).
OPTIMISTIC_HOLD_S = 3.0
ECHO_HOLD_MIN_S = 0.5
ECHO_HOLD_MAX_S = 10.0

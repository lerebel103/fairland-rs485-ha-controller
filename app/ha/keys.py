"""Every log-throttle key used in `app/ha/`, in one place (spec L3.2, L5.1).

Keys are string constants naming a condition. Never build one from a payload, an address or
exception text: the number of keys must stay bounded.
"""

from __future__ import annotations


class Keys:
    # MQTT bridge
    CONNECT = "mqtt_connect"
    PUBLISH = "mqtt_publish"
    RETRY = "mqtt_retry"
    HANDLER = "mqtt_handler"
    UNNAMED = "unnamed_raw_value"
    # settings handler
    SETTING_INVALID = "setting_invalid"
    SETTING_RETAINED = "setting_retained"
    SETTING_UNKNOWN = "setting_unknown"
    SETTING_REJECTED = "setting_rejected_by_store"
    PERSIST_FAILED = "settings_persist_failed"
    RECONNECT_FAILED = "settings_reconnect_failed"
    HOST_MISSING = "gateway_host_missing"
    INTERVAL_RANGE = "poll_interval_out_of_range"

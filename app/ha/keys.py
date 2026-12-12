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
    TIMEOUT_RANGE = "modbus_timeout_out_of_range"
    RETRIES_RANGE = "modbus_retries_out_of_range"
    APPLY_FAILED = "settings_apply_failed"
    # control handler
    CONTROL_INVALID = "control_invalid"
    CONTROL_UNKNOWN = "control_unknown"
    CONTROL_STALE = "control_retained"
    CONTROL_QUEUE_FULL = "control_queue_full"
    CONTROL_WRITE_FAILED = "control_write_failed"

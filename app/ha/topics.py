"""Topic and id builders. The layout is the design's 'Topic layout' table."""

from __future__ import annotations

import re

PREFIX = "fairland"
DEFAULT_NODE = "pool_heat_pump"
HA_STATUS_TOPIC = "homeassistant/status"

_NODE_RE = re.compile(r"[a-z0-9_]{1,32}")


def validate_node(node: str) -> str:
    """Return `node` if it is 1 to 32 characters of `[a-z0-9_]`, else raise ValueError."""
    if not isinstance(node, str) or _NODE_RE.fullmatch(node) is None:
        raise ValueError("node must be 1 to 32 characters of [a-z0-9_]")
    return node


def app_availability(node: str) -> str:
    return f"{PREFIX}/{node}/availability"


def pump_availability(node: str) -> str:
    return f"{PREFIX}/{node}/pump/availability"


def state_topic(node: str, component: str, key: str) -> str:
    return f"{PREFIX}/{node}/{component}/{key}/state"


def fault_attributes(node: str) -> str:
    return f"{PREFIX}/{node}/sensor/fault/attributes"


def diagnostic_state(node: str, name: str) -> str:
    return f"{PREFIX}/{node}/diagnostic/{name}/state"


def setting_state(node: str, key: str) -> str:
    return f"{PREFIX}/{node}/settings/{key}/state"


def setting_command(node: str, key: str) -> str:
    return f"{PREFIX}/{node}/settings/{key}/set"


def control_command(node: str, key: str) -> str:
    return f"{PREFIX}/{node}/control/{key}/set"


def control_state(node: str, key: str) -> str:
    return f"{PREFIX}/{node}/control/{key}/state"


def discovery_topic(component: str, node: str, key: str) -> str:
    return f"homeassistant/{component}/{node}_{key}/config"


def unique_id(node: str, key: str) -> str:
    return f"{PREFIX}_{node}_{key}"


def default_entity_id(component: str, node: str, key: str) -> str:
    return f"{component}.{node}_{key}"

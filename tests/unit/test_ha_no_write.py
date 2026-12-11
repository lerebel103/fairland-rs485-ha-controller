"""The Home Assistant side cannot write to the pump (spec P10.1, P10.2). No network, no hardware.

P10.1: the command port is a fake that records its calls. Whatever arrives on any topic, the only
calls are `enqueue` of a key that `profile.may_write` accepts, with a value that passed validation.
A gateway fake that records and rejects every use except `reconnect` is handed to the
settings handler, and random MQTT messages are fed to the bridge's incoming-message path.
The bridge logs and swallows handler exceptions, so the fake records each forbidden use in a
list that the test asserts empty; raising inside the fake alone would not be seen.

P10.2: an AST scan of `app/ha/`. Allowed from `app.modbus`:
- `from app.modbus.model import ...` of pure types only (Register, BoardProfile, Fault, Table,
  Codec, Evidence, Verification), or any name inside an `if TYPE_CHECKING:` block;
Forbidden everywhere in `app/ha/`:
- any `pymodbus` import, any other `app.modbus` module (codec, readonly_link, ...),
- the names `encode`, `to_raw` and `WRITE_FUNCTION_CODE` (import, name or attribute use),
  `<...>.codec.encode`, `<...>.codec.to_raw`, the write-check modules,
  and any call to a function or method named `write_*`.
A plain `str.encode()` is not Modbus and is not flagged.
"""

from __future__ import annotations

import ast
import asyncio
import logging
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.ha import topics
from app.ha.bridge import BrokerConfig, HaBridge
from app.ha.controls import ControlHandler, build_controls
from app.ha.settings import SettingsHandler
from app.log_throttle import LogThrottle
from app.modbus.boards.mwh366 import PROFILE
from tests.unit.fakes import FakeCommands, FakeIncoming, FakeMqtt, FakeSettings

NODE = "pool_heat_pump"
KEYS = ("gateway_host", "gateway_port", "poll_interval", "modbus_timeout", "modbus_retries")
COMMANDS = [topics.setting_command(NODE, k) for k in KEYS]
REAL_TOPICS = [*COMMANDS, topics.HA_STATUS_TOPIC, *(topics.setting_state(NODE, k) for k in KEYS)]
APP_HA = Path(__file__).resolve().parents[2] / "app" / "ha"


class StrictGateway:
    """Allows `reconnect(host, port)`, `set_timeout(seconds)` and `set_retries(n)` only (none sends a
    request). Anything else is recorded and raises AssertionError."""

    def __init__(self) -> None:
        self.reconnects: list[tuple[Any, Any]] = []
        self.timeouts: list[Any] = []
        self.retries: list[Any] = []
        self.forbidden: list[str] = []

    async def reconnect(self, host: str, port: int) -> None:
        self.reconnects.append((host, port))

    async def set_timeout(self, seconds: float) -> None:
        self.timeouts.append(seconds)

    def set_retries(self, retries: int) -> None:
        self.retries.append(retries)

    def __getattr__(self, name: str) -> Any:
        self.forbidden.append(name)
        raise AssertionError(f"the HA side touched the gateway member: {name}")


async def _no_sleep(_seconds: float) -> None:
    await asyncio.sleep(0)


async def _drive(messages: list[FakeIncoming]) -> tuple[StrictGateway, FakeMqtt]:
    gateway = StrictGateway()
    mqtt = FakeMqtt()
    app_settings = FakeSettings(gateway_host="gw.local")
    throttle = LogThrottle(logging.getLogger("test.no_write"))
    handler = SettingsHandler(app_settings, gateway, NODE, throttle=throttle, sleep=_no_sleep)  # type: ignore[arg-type]
    bridge = HaBridge(
        PROFILE,
        NODE,
        "0.0.0",
        BrokerConfig("broker.local", 1883, None, None),
        mqtt,
        handler,
        app_settings,
        throttle=throttle,
        sleep=_no_sleep,
        rng=lambda: 0.0,
    )
    for message in messages:
        await bridge._on_message(mqtt, message)
    for _ in range(20):  # let the debounced reconnect task run
        await asyncio.sleep(0)
    await handler.aclose()
    return gateway, mqtt


def _check(gateway: StrictGateway) -> None:
    assert gateway.forbidden == []
    for host, port in gateway.reconnects:
        assert isinstance(host, str)
        assert isinstance(port, int)
        assert not isinstance(port, bool)


topic_st = st.one_of(st.sampled_from(REAL_TOPICS), st.text(max_size=60), st.text(alphabet="/#+$a_b", max_size=30))
payload_st = st.one_of(
    st.binary(max_size=40),
    st.sampled_from([b"online", b"offline", b"", b"4196", b"1", b"30", b"31", b"0", b"gw2.local", b"\xff\xfe"]),
    st.text(max_size=20).map(str.encode),
)
message_st = st.builds(FakeIncoming, topic_st, payload_st, st.booleans())


@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(message_st, max_size=8))
def test_random_messages_cause_no_modbus_request(messages: list[FakeIncoming]) -> None:
    """P10.1: whatever arrives, the gateway sees at most `reconnect(host, port)`."""
    gateway, _ = asyncio.run(_drive(messages))
    _check(gateway)


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    st.lists(
        st.builds(
            FakeIncoming,
            st.sampled_from(COMMANDS),
            st.one_of(
                st.integers(-10, 70000).map(lambda n: str(n).encode()),
                st.from_regex(r"[a-z0-9.\-]{1,20}", fullmatch=True).map(str.encode),
                st.binary(max_size=20),
            ),
            st.booleans(),
        ),
        max_size=8,
    )
)
def test_valid_and_invalid_setting_commands_cause_no_modbus_request(messages: list[FakeIncoming]) -> None:
    """P10.1: setting commands, valid or not, retained or not, reach only `reconnect`."""
    gateway, _ = asyncio.run(_drive(messages))
    _check(gateway)


def test_valid_commands_do_reach_reconnect_only() -> None:
    """Sanity: a valid host and port command does trigger `reconnect`, and nothing else."""
    messages = [
        FakeIncoming(topics.setting_command(NODE, "gateway_host"), b"other.local"),
        FakeIncoming(topics.setting_command(NODE, "gateway_port"), b"5000"),
    ]
    gateway, _ = asyncio.run(_drive(messages))
    assert gateway.forbidden == []
    assert gateway.reconnects == [("other.local", 5000)]


def test_valid_timeout_and_retries_commands_reach_only_their_setters() -> None:
    messages = [
        FakeIncoming(topics.setting_command(NODE, "modbus_timeout"), b"1.5"),
        FakeIncoming(topics.setting_command(NODE, "modbus_retries"), b"4"),
    ]
    gateway, _ = asyncio.run(_drive(messages))
    assert gateway.forbidden == [] and gateway.reconnects == []
    assert gateway.timeouts == [1.5] and gateway.retries == [4]


def test_strict_gateway_records_other_use() -> None:
    gateway = StrictGateway()
    with pytest.raises(AssertionError):
        gateway.write_coil  # noqa: B018
    assert gateway.forbidden == ["write_coil"]


# --- P10.1: the command port ------------------------------------------------------------------

CONTROL_KEYS = (
    "power",
    "operating_mode",
    "power_mode",
    "target_temp_auto",
    "target_temp_heating",
    "target_temp_cooling",
)
CLIMATE_KEYS = ("climate/mode", "climate/temperature", "climate/preset")
CONTROL_COMMANDS = [topics.control_command(NODE, k) for k in (*CONTROL_KEYS, *CLIMATE_KEYS)]
OBSERVED = {
    "power": False,
    "operating_mode": 1,
    "power_mode": 0,
    "target_temp_auto": 25.0,
    "target_temp_heating": 28.0,
    "target_temp_cooling": 22.0,
}
RANGES = {spec.key: (spec.minimum, spec.maximum) for spec in build_controls(PROFILE) if spec.component == "number"}
control_topic_st = st.one_of(st.sampled_from(CONTROL_COMMANDS), topic_st)
control_payload_st = st.one_of(
    payload_st,
    st.sampled_from(
        [b"ON", b"OFF", b"off", b"auto", b"heat", b"cool", b"Smart", b"Silence", b"Super silence", b"Turbo", b"turbo"]
    ),
    st.integers(-5, 60).map(lambda n: str(n).encode()),
    st.floats(allow_nan=True, allow_infinity=True).map(lambda f: repr(f).encode()),
)


async def _drive_controls(messages: list[FakeIncoming]) -> FakeCommands:
    commands = FakeCommands()
    mqtt = FakeMqtt()
    app_settings = FakeSettings(gateway_host="gw.local")
    throttle = LogThrottle(logging.getLogger("test.no_write"))
    handler = SettingsHandler(app_settings, StrictGateway(), NODE, throttle=throttle, sleep=_no_sleep)  # type: ignore[arg-type]
    controls = ControlHandler(PROFILE, NODE, commands, throttle=throttle)
    controls.observe(OBSERVED, True)
    bridge = HaBridge(
        PROFILE,
        NODE,
        "0.0.0",
        BrokerConfig("broker.local", 1883, None, None),
        mqtt,
        handler,
        app_settings,
        control_handler=controls,
        throttle=throttle,
        sleep=_no_sleep,
        rng=lambda: 0.0,
    )
    for message in messages:
        await bridge._on_message(mqtt, message)
    await handler.aclose()
    return commands


def _check_calls(commands: FakeCommands) -> None:
    for key, value in commands.calls:
        assert PROFILE.may_write(key), key
        if key == "power":
            assert isinstance(value, bool)
        elif key in ("operating_mode", "power_mode"):
            assert isinstance(value, int) and not isinstance(value, bool)
            assert value in PROFILE.value_names[key]
        else:
            low, high = RANGES[key]
            assert isinstance(value, float)
            assert low <= value <= high


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(st.builds(FakeIncoming, control_topic_st, control_payload_st, st.booleans()), max_size=10))
def test_random_messages_only_enqueue_allowed_keys_with_valid_values(messages: list[FakeIncoming]) -> None:
    """P10.1: the command port sees only `enqueue` of a key that passes `may_write`, with a valid value."""
    _check_calls(asyncio.run(_drive_controls(messages)))


def test_a_valid_command_is_enqueued_and_a_retained_one_is_not() -> None:
    messages = [
        FakeIncoming(topics.control_command(NODE, "power_mode"), b"Turbo"),
        FakeIncoming(topics.control_command(NODE, "power"), b"ON", True),
        FakeIncoming(topics.control_command(NODE, "climate/temperature"), b"30"),
        FakeIncoming(topics.control_command(NODE, "forced_defrost"), b"ON"),
    ]
    commands = asyncio.run(_drive_controls(messages))
    assert commands.calls == [("power_mode", 3), ("target_temp_heating", 30.0)]


def test_the_port_is_never_given_a_key_off_the_allowlist() -> None:
    commands = asyncio.run(
        _drive_controls([FakeIncoming(topics.control_command(NODE, k), b"1") for k in ("slave_number", "defrost")])
    )
    assert commands.calls == []


# --- P10.2: imports and use, by AST ------------------------------------------------------------

PURE_TYPES = {"Register", "BoardProfile", "Fault", "Table", "Codec", "Evidence", "Verification"}
FORBIDDEN_NAMES = {"encode", "to_raw", "WRITE_FUNCTION_CODE"}


def _is_type_checking(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _violations(tree: ast.Module) -> list[str]:
    found: list[str] = []
    type_checking: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and _is_type_checking(node.test):
            type_checking.update(id(n) for stmt in node.body for n in ast.walk(stmt))

    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        guarded = id(node) in type_checking
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == "pymodbus":
                    found.append(f"{line}: import {alias.name}")
                elif alias.name.startswith("app.modbus") and not guarded:
                    found.append(f"{line}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            names = {a.name for a in node.names}
            if module.split(".")[0] == "pymodbus":
                found.append(f"{line}: from {module} import ...")
            if names & FORBIDDEN_NAMES:
                found.append(f"{line}: imports {sorted(names & FORBIDDEN_NAMES)} from {module}")
            if module.startswith("app.modbus") and not guarded:
                if module != "app.modbus.model" or not names <= PURE_TYPES:
                    found.append(f"{line}: from {module} import {sorted(names)}")
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            found.append(f"{line}: name {node.id}")
        elif isinstance(node, ast.Attribute):
            if node.attr == "WRITE_FUNCTION_CODE":
                found.append(f"{line}: attribute {node.attr}")
            if node.attr in {"encode", "to_raw"}:
                owner = node.value
                owner_name = owner.id if isinstance(owner, ast.Name) else getattr(owner, "attr", "")
                if owner_name in {"codec", "model", "modbus"}:
                    found.append(f"{line}: {owner_name}.{node.attr}")
            if node.attr.startswith("write_"):
                found.append(f"{line}: attribute {node.attr}")
        elif isinstance(node, ast.Call):
            func = node.func
            called = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            if called.startswith("write_"):
                found.append(f"{line}: call {called}")
    return found


def test_app_ha_has_python_files() -> None:
    assert len(list(APP_HA.glob("*.py"))) >= 5


@pytest.mark.parametrize("path", sorted(APP_HA.rglob("*.py")), ids=lambda p: p.name)
def test_app_ha_imports_nothing_that_writes(path: Path) -> None:
    """P10.2: no Modbus encode, write function code or pymodbus in `app/ha/`."""
    violations = _violations(ast.parse(path.read_text(), filename=str(path)))
    assert violations == []


@pytest.mark.parametrize(
    "source",
    [
        "from app.modbus.codec import encode",
        "from app.modbus.codec import decode",
        "import app.modbus.codec",
        "from pymodbus.client import AsyncModbusTcpClient",
        "import pymodbus",
        "from app.modbus.model import WRITE_FUNCTION_CODE",
        "from app.modbus.model import BoardProfile, build",
        "from app.modbus import codec\ncodec.encode(p, 'k', 1)",
        "client.write_coil(0, True)",
        "write_register(1)",
        "from app.modbus.readonly_link import ReadonlyLink",
        "from app.modbus.codec import to_raw",
        "from app.modbus import codec\ncodec.to_raw(r, 1)",
        "from app.modbus.write_check_link import WriteCheckLink",
        "import app.modbus.write_check",
    ],
)
def test_scanner_flags_forbidden_code(source: str) -> None:
    assert _violations(ast.parse(source)) != []


@pytest.mark.parametrize(
    "source",
    [
        "from app.modbus.model import BoardProfile, Register, Fault, Table, Codec, Verification",
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from app.modbus.codec import Anything",
        "payload = 'x'.encode()",
    ],
)
def test_scanner_allows_pure_types(source: str) -> None:
    assert _violations(ast.parse(source)) == []


# ---- The write-check program stays isolated (change write-check) --------------------------

APP = APP_HA.parent
WRITE_CHECK_MODULES = {"write_check.py", "write_check_link.py", "write_check_report.py"}


def _imported_modules(tree: ast.Module) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module or "")
            found |= {f"{node.module}.{a.name}" for a in node.names}
    return found


@pytest.mark.parametrize(
    "path",
    sorted(p for p in APP.rglob("*.py") if p.name not in WRITE_CHECK_MODULES),
    ids=lambda p: str(p.relative_to(APP)),
)
def test_only_the_write_check_program_uses_its_sender_or_to_raw(path: Path) -> None:
    tree = ast.parse(path.read_text(), filename=str(path))
    modules = _imported_modules(tree)
    assert not {m for m in modules if "write_check" in m}
    if path.name != "codec.py":
        assert "app.modbus.codec.to_raw" not in modules
        assert not any(isinstance(n, ast.Attribute) and n.attr == "to_raw" for n in ast.walk(tree))

#!/usr/bin/env bash
#
# serial-bridge.sh - transparent RS485 serial to TCP bridge, built on socat.
#
# WHAT IT DOES
#   Listens on a TCP port and relays raw bytes, in both directions, between the
#   connected client and a serial device (typically a USB RS485 adapter). It
#   knows nothing about Modbus: it does not parse, filter or convert frames.
#   Clients must therefore speak Modbus RTU over TCP (the app and the probe
#   with `--framing rtu`), exactly as with a transparent gateway such as the
#   USR-WIFI232-610.
#
#   Use it to replace an unreliable wifi/serial gateway with a USB RS485
#   adapter plugged into the machine running this script.
#
# USAGE
#   bin/serial-bridge.sh <serial-device> [options]
#
#   <serial-device>   Required, always the first argument. For example
#                     /dev/ttyUSB0 (Linux) or /dev/cu.usbserial-1420 (macOS).
#
# OPTIONS (defaults match the reference gateway: 9600 8N1, TCP port 502)
#   -b, --baud <rate>        Baud rate.                       Default: 9600
#   -d, --data-bits <5-8>    Data bits.                       Default: 8
#   -p, --parity <p>         none, even or odd.               Default: none
#   -s, --stop-bits <1|2>    Stop bits.                       Default: 1
#   -l, --listen <port>      TCP port to listen on.           Default: 502
#   -a, --bind <address>     Local address to listen on.      Default: all
#   -h, --help               Show this help.
#
# EXAMPLES
#   sudo bin/serial-bridge.sh /dev/ttyUSB0
#   bin/serial-bridge.sh /dev/ttyUSB0 --baud 19200 --parity even -l 5020
#
# NOTES
#   - Ports below 1024 (including 502) need root on Linux and macOS. Use
#     `-l 5020` or similar to run without it, then point the client at it.
#   - Only one client is served at a time, which keeps to the bus rule of a
#     single master. A second client waits until the first disconnects. The
#     bridge restarts by itself after each disconnect or serial error.
#   - There is no write protection here. Anything that connects can write to
#     the pump, bypassing the app's write allowlist. Only connect the app or
#     the read-only probe, and do not expose the port beyond a trusted network
#     (use --bind 127.0.0.1 if the client is on the same machine).
#   - Stop with Ctrl-C.
#   - Requires socat (`brew install socat` or `apt install socat`).

set -euo pipefail

usage() {
  # Print the leading comment block (without the shebang) as help text.
  sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed -e 's/^# \{0,1\}//' -e 's/^#$//'
}

die() {
  echo "serial-bridge: $*" >&2
  echo "Try: $0 --help" >&2
  exit 2
}

case "${1:-}" in
  -h | --help) usage; exit 0 ;;
  "") die "missing serial device (first argument)" ;;
  -*) die "the serial device must be the first argument, got option '$1'" ;;
esac

device=$1
shift

baud=9600
data_bits=8
parity=none
stop_bits=1
port=502
bind=""

need_value() {
  [[ $# -ge 2 ]] || die "option '$1' needs a value"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -b | --baud) need_value "$@"; baud=$2; shift 2 ;;
    -d | --data-bits) need_value "$@"; data_bits=$2; shift 2 ;;
    -p | --parity) need_value "$@"; parity=$2; shift 2 ;;
    -s | --stop-bits) need_value "$@"; stop_bits=$2; shift 2 ;;
    -l | --listen) need_value "$@"; port=$2; shift 2 ;;
    -a | --bind) need_value "$@"; bind=$2; shift 2 ;;
    -h | --help) usage; exit 0 ;;
    *) die "unknown argument '$1'" ;;
  esac
done

command -v socat >/dev/null 2>&1 || die "socat not found (brew install socat, or apt install socat)"
[[ -e $device ]] || die "serial device '$device' does not exist"
[[ -r $device && -w $device ]] || die "no read/write access to '$device' (try sudo, or add your user to the dialout group)"
[[ $baud =~ ^[0-9]+$ && $baud -gt 0 ]] || die "baud must be a positive integer, got '$baud'"
[[ $data_bits =~ ^[5-8]$ ]] || die "data bits must be 5, 6, 7 or 8, got '$data_bits'"
[[ $stop_bits =~ ^[12]$ ]] || die "stop bits must be 1 or 2, got '$stop_bits'"
[[ $port =~ ^[0-9]+$ && $port -ge 1 && $port -le 65535 ]] || die "listen port must be 1-65535, got '$port'"
if [[ -n $bind && ! $bind =~ ^[A-Za-z0-9.:_-]+$ ]]; then
  die "invalid bind address '$bind'"
fi

serial_opts="raw,echo=0,b${baud},cs${data_bits}"
case "$parity" in
  none) serial_opts+=",parenb=0" ;;
  even) serial_opts+=",parenb=1,parodd=0" ;;
  odd) serial_opts+=",parenb=1,parodd=1" ;;
  *) die "parity must be none, even or odd, got '$parity'" ;;
esac
if [[ $stop_bits == 2 ]]; then
  serial_opts+=",cstopb=1"
else
  serial_opts+=",cstopb=0"
fi

listen="TCP-LISTEN:${port},reuseaddr"
[[ -n $bind ]] && listen+=",bind=${bind}"

parity_letter=$(echo "${parity:0:1}" | tr '[:lower:]' '[:upper:]')
echo "serial-bridge: ${device} (${baud} ${data_bits}${parity_letter}${stop_bits}) <-> TCP ${bind:-*}:${port}"
echo "serial-bridge: one client at a time, Ctrl-C to stop"

trap 'echo; echo "serial-bridge: stopped"; exit 0' INT TERM

# No `fork`: socat serves a single connection, then exits. The loop re-listens,
# which enforces one client (one bus master) at a time.
while true; do
  socat "${listen}" "FILE:${device},${serial_opts}" || echo "serial-bridge: socat exited ($?), restarting" >&2
  sleep 1
done

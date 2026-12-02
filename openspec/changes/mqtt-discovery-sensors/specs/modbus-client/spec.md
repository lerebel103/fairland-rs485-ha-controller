# Spec Delta
## ADDED Requirements
### Requirement: Reconnect to a new address on request (C6)
A TCP client SHALL switch to a new gateway host and port on request, without changing the unit id, the framing or the write rules.
#### Scenario: 6.1
- **WHEN** a reconnect to a new address is requested while a request is in flight
- **THEN** the client SHALL wait for that request to finish, SHALL close the old link, and SHALL send no request to the old address afterwards.
#### Scenario: 6.2
- **WHEN** a reconnect to a new address has been requested
- **THEN** the next read SHALL connect to the new address without waiting for an earlier backoff, a failed connection to it SHALL back off as usual, and no read SHALL be split across two addresses.
#### Scenario: 6.4
- **WHEN** the address changes while a poll pass is running
- **THEN** the client SHALL discard that whole pass, return it with every block failed, and read no further block of it, so no snapshot holds readings from two addresses.
#### Scenario: 6.3
- **WHEN** a reconnect is requested on a serial client
- **THEN** the client SHALL refuse and SHALL leave the link unchanged.

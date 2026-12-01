# KirbyAM developer guide

## Game logic and generation

1. [Fix a logic bug](fixing-logic-bugs.md): find the owning JSON, reproduce the seed, and verify the route.
2. [Room JSON schema](../data/regions/rooms_schema.md) and [traversal logic](../docs/traversal-logic.md): understand what the data models and how generation uses it.
3. [Generation fuzzing](generation-fuzzing.md): run solo and mixed-world checks and interpret a rejection.

## ROM, client, and packaging

- [Location checks](runtime-location-checks.md) and [item delivery](runtime-item-delivery-and-native-intercepts.md): trace a native signal through to the client.
- [Protocol contract](../PROTOCOL.md): mailbox fields, acknowledgment behavior, and transport registers.
- [Area Keys and Hub protocol](area-keys-integration.md): shared generation and runtime invariants.
- [Archipelago 0.6.8 integration](upstream-0.6.8.md): upstream baseline, deliberate fork differences, and stock package checks.

## Historical evidence

[Architecture notes](kirbyam-world-architecture-notes.md) explain earlier design decisions. [Starting-permission audit](starting-permission-removal-audit.md) records exact old seeds, native witnesses and historical CI results. Neither replaces the current JSON, code, or schema.

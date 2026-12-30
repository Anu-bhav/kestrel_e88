"""Shared command names, wire aliases and ownership policy constants."""

from __future__ import annotations

# Flight-affecting one-shot commands require that no other active pilot owns
# the controls. Safety commands remain globally available so any client can
# always stop the drone. ``flip`` is the stock app's flag-0x08 stunt (full
# stick deflection) and is additionally gated by FlightController.enable_flip.
FLIGHT_COMMANDS = frozenset({"takeoff", "calibrate", "toggle_headless", "flip"})
SAFETY_COMMANDS = frozenset({"land", "estop"})
COMMANDS = frozenset(FLIGHT_COMMANDS | SAFETY_COMMANDS)
COMMAND_ALIASES = {"emergency_stop": "estop"}


def canonical_command(name: str) -> str:
    """Map accepted wire aliases (e.g. emergency_stop) to canonical names."""
    return COMMAND_ALIASES.get(name, name)

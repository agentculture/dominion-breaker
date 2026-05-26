"""Entity-name validation shared by the store and lease layers.

Entity names become path segments under ``.dominion/`` (``<Entity>.json``,
``<Entity>.lease``). Without validation, a name like ``../../etc/x`` would
escape ``.dominion/`` and let a CLI caller write or unlink arbitrary files.
Both the store and the lease layer route names through
:func:`validate_entity_name` so traversal is blocked at every chokepoint.
"""

from __future__ import annotations

import re

# Letters, digits, and the three safe punctuation chars domain names use
# (``_`` ``-`` ``.``). No path separators; ``..`` is rejected separately.
_VALID = re.compile(r"^[A-Za-z0-9_.\-]+$")


def validate_entity_name(entity: str) -> str:
    """Return ``entity`` unchanged if it is a safe single path segment.

    Raises :class:`ValueError` for empty names, names containing a path
    separator (``/`` or ``\\``), a ``..`` traversal sequence, or any character
    outside ``[A-Za-z0-9_.-]``.
    """
    if (
        not entity
        or "/" in entity
        or "\\" in entity
        or ".." in entity
        or entity in (".",)
        or not _VALID.match(entity)
    ):
        raise ValueError(
            f"invalid entity name {entity!r}: must be non-empty and contain only "
            "letters, digits, '_', '.', '-' (no path separators or '..')"
        )
    return entity

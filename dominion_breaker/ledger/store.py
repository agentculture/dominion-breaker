"""Per-entity ledger store with atomic, single-owner writes.

Each domain entity is persisted to its own JSON file::

    <root>/.dominion/entities/<Entity>.json

with the shape::

    {"entity": "<name>", "owner": "<agent>", "claims": [ {...}, ... ]}

**Why a file per entity.** dominion-breaker runs many agents (subagents or
independent sessions) that each *own* one entity and append claims to the
shared ledger. Rather than guard a single shared file with locks, the design
makes contention structurally impossible: there is no file that two agents
write to. One entity, one file, one owner, one writer. This module is the
mechanism that enforces that contract.

**Atomicity.** Every write goes to a temp file in the *same directory* and is
moved into place with :func:`os.replace`, which is atomic on POSIX. A reader
therefore only ever observes the complete pre-write or complete post-write
file — never a torn or half-flushed one — even with no locking at all. An
append re-reads the current file, adds the claim, and atomically replaces it,
so a single owner's sequential appends never lose data.

The store keeps claims as opaque JSON-serializable ``dict`` objects. It does
**not** know about (or import) the evidence module — that decoupling is
deliberate so the two can evolve in parallel.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from dominion_breaker.ledger._names import validate_entity_name


class OwnershipError(RuntimeError):
    """Raised when an agent that is not the entity's owner tries to write it.

    Single ownership is the invariant that makes the file-per-entity scheme
    safe: if a second agent could write an entity, two writers could race on
    one file. We refuse that write rather than corrupt the ledger.
    """


class EntityStore:
    """Read/write the per-entity claim ledger rooted at ``root``.

    The store is stateless beyond ``root`` — it holds no in-memory cache, so
    every read reflects what is currently on disk (important when other
    processes own other entities). Construct one per process; it is cheap.
    """

    def __init__(self, root: Path) -> None:
        self._root = Path(root)

    # -- paths -------------------------------------------------------------
    @property
    def entities_dir(self) -> Path:
        """Directory holding one ``<Entity>.json`` per entity."""
        return self._root / ".dominion" / "entities"

    def _entity_path(self, entity: str) -> Path:
        # Validate first: the name becomes a path segment, so reject anything
        # that could traverse out of `.dominion/entities/` (see _names.py).
        validate_entity_name(entity)
        return self.entities_dir / f"{entity}.json"

    @contextlib.contextmanager
    def _write_lock(self) -> Iterator[None]:
        """Hold an exclusive ``flock`` on the entities dir while mutating a file.

        Read-modify-write (read claims, append, atomically replace) is not
        atomic on its own: two writers could both read the old state and the
        last ``os.replace`` would drop the other's claim — and the first-write
        auto-create has the same TOCTOU. The single-owner invariant makes this
        rare, but a single owner running two processes can still hit it.

        We take the lock on the *directory's* file descriptor rather than a
        lock file, so serialization costs no on-disk artifact (keeping the
        ledger strictly per-entity ``*.json`` with nothing else alongside).
        flock is advisory but inode-scoped, so it holds across processes.
        """
        self.entities_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.entities_dir), os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    # -- public API --------------------------------------------------------
    def create_entity(self, entity: str, owner: str) -> None:
        """Register ``entity`` as owned by ``owner`` (idempotent for the owner).

        If the entity does not yet exist, write a fresh file with empty claims.
        If it already exists and ``owner`` matches, this is a no-op (existing
        claims are preserved). If it exists with a *different* owner, raise
        :class:`OwnershipError`.
        """
        path = self._entity_path(entity)  # validates the name before we touch disk
        with self._write_lock():
            if path.exists():
                existing = self._read_raw(path)
                self._require_owner(entity, existing["owner"], owner)
                return  # idempotent: keep existing claims untouched
            self._atomic_write(path, {"entity": entity, "owner": owner, "claims": []})

    def add_claim(self, entity: str, claim: dict[str, Any], owner: str) -> None:
        """Append ``claim`` to ``entity``, creating it for ``owner`` if needed.

        Re-reads the current file, appends, and atomically replaces it so a
        single owner's sequential appends accumulate without loss. Writes by a
        non-owner raise :class:`OwnershipError` and leave the file untouched.
        """
        path = self._entity_path(entity)  # validates the name before we touch disk
        with self._write_lock():
            if path.exists():
                data = self._read_raw(path)
                self._require_owner(entity, data["owner"], owner)
            else:
                data = {"entity": entity, "owner": owner, "claims": []}
            data["claims"].append(claim)
            self._atomic_write(path, data)

    def read_entity(self, entity: str) -> dict[str, Any]:
        """Return the on-disk record for ``entity`` (raises ``KeyError`` if absent)."""
        path = self._entity_path(entity)
        if not path.exists():
            raise KeyError(entity)
        return self._read_raw(path)

    def list_entities(self) -> list[str]:
        """Return sorted entity names present in the store (empty if none)."""
        directory = self.entities_dir
        if not directory.is_dir():
            return []
        return sorted(p.stem for p in directory.glob("*.json"))

    # -- internals ---------------------------------------------------------
    @staticmethod
    def _require_owner(entity: str, recorded_owner: str, owner: str) -> None:
        if recorded_owner != owner:
            raise OwnershipError(
                f"entity {entity!r} is owned by {recorded_owner!r}, "
                f"not {owner!r}; only the owner may write it"
            )

    @staticmethod
    def _read_raw(path: Path) -> dict[str, Any]:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    @staticmethod
    def _atomic_write(path: Path, data: dict[str, Any]) -> None:
        """Serialize ``data`` to ``path`` atomically via temp-file + ``os.replace``.

        The temp file is created in the destination's own directory so that
        :func:`os.replace` is a same-filesystem rename (atomic on POSIX). We
        ``flush`` + ``fsync`` the temp file before the rename so the bytes are
        durable before they become visible under the final name.
        """
        directory = path.parent
        directory.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        # NamedTemporaryFile in the same dir; we rename it into place ourselves.
        fd, tmp_name = tempfile.mkstemp(dir=directory, prefix=f".{path.stem}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, path)  # atomic on POSIX
        except BaseException:
            # On any failure, do not leave a stray temp file behind.
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass
            raise

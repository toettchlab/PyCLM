"""
Abstractions for moving the microscope stage to a MicroscopePosition.

Subclass PositionMover to implement hardware-specific focus maintenance.
Register a custom mover via Controller(position_mover=...) or by passing it
to run_pyclm().
"""

import inspect
import logging
from abc import ABC, abstractmethod
from time import sleep, time

logger = logging.getLogger(__name__)


class PositionMover(ABC):
    """
    Abstract base for stage movement.  Implement ``move_to`` for your hardware.

    Returns
    -------
    (z_moved, new_z) : tuple[bool, float]
        ``z_moved`` is True when a z-axis adjustment was made.
        ``new_z`` is the actual z coordinate reported by the core after the move.
    """

    @abstractmethod
    def move_to(self, position, core) -> tuple[bool, float]:
        """Move the stage to *position* using *core*."""

    # A z-stack moves the focus drive away from the position's home z and
    # back. A mover whose hardware holds focus by itself (a focus lock) turns
    # that off for the stack and on again once the drive is back home.
    def stack_begin(self, core) -> None:  # noqa: B027 (optional hook)
        """Called before the first slice of a z-stack (the stage is at the home z)."""

    def stack_end(self, core, home_z: float) -> None:
        """Called after the last slice: bring the focus drive back to ``home_z``."""
        core.setPosition(home_z)


class BasicPositionMover(PositionMover):
    """
    Simple XYZ mover with no focus-maintenance polling.

    Moves XY then Z and returns the position reported by the core.
    Suitable for microscopes without hardware autofocus or when using the
    simulated core in dry-run mode.
    """

    def move_to(self, position, core) -> tuple[bool, float]:
        start = time()

        logger.info(f"moving to xy ({position.x}, {position.y})")
        core.setXYPosition(position.x, position.y)

        logger.info(f"moving to z {position.z}")
        core.setPosition(position.z)

        logger.info(f"move took {time() - start:.3f}s")
        return True, core.getZPosition()


class PFSPositionMover(PositionMover):
    """
    Position mover for Nikon microscopes with the Perfect Focus System (PFS).

    Moves to XY/Z, applies an optional PFS offset stored in
    ``position.extras["PFSOffset"]``, then polls the PFS status property until
    focus is confirmed locked, raising ``TimeoutError`` after ``PFS_TIMEOUT_S``.

    The PFS can switch itself off (the interface was lost, or someone pressed
    the button) and then ignore a repeated "On"; while waiting, the mover
    switches focus maintenance off and on again every ``PFS_RETRY_S``.
    Override ``PFS_DEVICE``, ``PFS_MAINTENANCE_PROPERTY``, ``PFS_STATUS_PROPERTY``,
    and ``PFS_LOCKED_VALUE`` on a subclass if your hardware differs.
    """

    PFS_DEVICE = "PFS"
    PFS_MAINTENANCE_PROPERTY = "FocusMaintenance"
    PFS_STATUS_PROPERTY = "PFS Status"
    PFS_LOCKED_VALUE = "0000001100001010"
    PFS_TIMEOUT_S = 30.0
    PFS_POLL_S = 0.01
    PFS_RETRY_S = 5.0  # no lock after this long: switch focus maintenance off and on

    def move_to(self, position, core) -> tuple[bool, float]:
        start = time()

        pfs_offset = position.extras.get("PFSOffset")

        # Move Z down first if needed to avoid objective collision on XY slew
        if position.z < core.getZPosition():
            core.setPosition(position.z)

        logger.info(f"moving to xy ({position.x}, {position.y})")
        core.setXYPosition(position.x, position.y)

        logger.info(f"moving to z {position.z}")
        core.setPosition(position.z)

        if pfs_offset is not None:
            logger.info(f"setting PFS offset {pfs_offset}")
            core.setAutoFocusOffset(pfs_offset)

        core.setProperty(self.PFS_DEVICE, self.PFS_MAINTENANCE_PROPERTY, "On")
        retries = self._await_lock(core, position, pfs_offset)

        if retries:
            logger.warning(
                f"PFS locked after {retries} restart(s) of focus maintenance"
            )

        logger.info(f"move+focus took {time() - start:.3f}s")
        return True, core.getZPosition()

    def stack_begin(self, core) -> None:
        """Focus maintenance off: the PFS would pull every slice back to the home z."""
        core.setProperty(self.PFS_DEVICE, self.PFS_MAINTENANCE_PROPERTY, "Off")

    def stack_end(self, core, home_z: float) -> None:
        """Back to the home z, focus maintenance on, and wait for the lock."""
        core.setPosition(home_z)
        core.setProperty(self.PFS_DEVICE, self.PFS_MAINTENANCE_PROPERTY, "On")
        retries = self._await_lock(core, None, None)
        if retries:
            logger.warning(
                f"PFS locked after a z-stack after {retries} restart(s) of "
                "focus maintenance"
            )

    def _await_lock(self, core, position, pfs_offset) -> int:
        """Poll until the PFS reports lock; returns the number of restarts it took."""
        lock_start = time()
        seen: dict[str, int] = {}
        retries = 0
        next_retry = lock_start + self.PFS_RETRY_S
        while (
            status := core.getProperty(self.PFS_DEVICE, self.PFS_STATUS_PROPERTY)
        ) != self.PFS_LOCKED_VALUE:
            seen[status] = seen.get(status, 0) + 1
            if time() - lock_start > self.PFS_TIMEOUT_S:
                # the status strings seen say why: searching, out of range, off
                history = ", ".join(f"{s!r} x{n}" for s, n in seen.items())
                where = (
                    "after a z-stack"
                    if position is None
                    else f"at x={position.x}, y={position.y}, z={position.z}"
                )
                raise TimeoutError(
                    f"PFS did not report focus lock within {self.PFS_TIMEOUT_S}s "
                    f"{where} "
                    f"(offset {pfs_offset}, z now {core.getZPosition():.2f}); "
                    f"status seen: {history}; focus maintenance was switched "
                    f"off and on {retries} time(s)"
                )
            if time() >= next_retry:
                retries += 1
                next_retry = time() + self.PFS_RETRY_S
                logger.warning(
                    f"PFS not locked after {time() - lock_start:.1f}s (status "
                    f"{status!r}); switching focus maintenance off and on "
                    f"(attempt {retries})"
                )
                self._restart_focus_maintenance(core)
            sleep(self.PFS_POLL_S)
        return retries

    def _restart_focus_maintenance(self, core) -> None:
        """Off then on: a repeated "On" alone does not restart a PFS that switched itself off."""
        try:
            core.setProperty(self.PFS_DEVICE, self.PFS_MAINTENANCE_PROPERTY, "Off")
            sleep(0.2)
            core.setProperty(self.PFS_DEVICE, self.PFS_MAINTENANCE_PROPERTY, "On")
        except Exception as e:
            logger.warning(f"restarting PFS focus maintenance failed: {e}")


class PFSKeepLockMover(PFSPositionMover):
    """
    PFS mover that leaves a running lock alone.

    When focus maintenance is already locked at the position's offset, it only
    moves XY and waits for the lock to settle: no z moves, no offset write and
    no repeated "On" (on the Ti2 a z move with the PFS on drops the lock, which
    shows as the PFS switching off and on at every field). If the lock is not
    back within ``KEEP_LOCK_S``, or the PFS is off, out of lock or at another
    offset, it falls back to the full ``PFSPositionMover`` visit.
    """

    KEEP_LOCK_S = 3.0
    OFFSET_TOLERANCE = 0.5

    def _locked_at(self, core, pfs_offset) -> bool:
        try:
            if (
                core.getProperty(self.PFS_DEVICE, self.PFS_STATUS_PROPERTY)
                != self.PFS_LOCKED_VALUE
            ):
                return False
            if core.getProperty(self.PFS_DEVICE, self.PFS_MAINTENANCE_PROPERTY) != "On":
                return False
            if (
                pfs_offset is not None
                and abs(core.getAutoFocusOffset() - float(pfs_offset))
                > self.OFFSET_TOLERANCE
            ):
                return False
        except Exception as e:
            logger.warning(f"cannot read the PFS state ({e}); full move")
            return False
        return True

    def move_to(self, position, core) -> tuple[bool, float]:
        start = time()
        if not self._locked_at(core, position.extras.get("PFSOffset")):
            return super().move_to(position, core)

        logger.info(f"PFS locked: moving to xy ({position.x}, {position.y}) only")
        core.setXYPosition(position.x, position.y)
        core.waitForDevice(core.getXYStageDevice())
        lock_start = time()
        while (
            core.getProperty(self.PFS_DEVICE, self.PFS_STATUS_PROPERTY)
            != self.PFS_LOCKED_VALUE
        ):
            if time() - lock_start > self.KEEP_LOCK_S:
                logger.warning(
                    f"PFS lock not back {self.KEEP_LOCK_S:.1f}s after the xy move; full move"
                )
                return super().move_to(position, core)
            sleep(self.PFS_POLL_S)
        logger.info(f"move+focus (lock kept) took {time() - start:.3f}s")
        return True, core.getZPosition()


MOVERS: dict[str, type[PositionMover]] = {
    "basic": BasicPositionMover,
    "pfs": PFSPositionMover,
    "pfs_keep": PFSKeepLockMover,
}


def resolve_mover(spec: str) -> type[PositionMover]:
    """
    The :class:`PositionMover` subclass named by ``spec``: one of
    :data:`MOVERS` (``"basic"``, ``"pfs"``) or a dotted path
    ``"package.module:ClassName"`` to a custom subclass.
    """
    key = (spec or "basic").strip()
    if key.lower() in MOVERS:
        return MOVERS[key.lower()]
    if ":" not in key:
        raise ValueError(
            f"position_mover {spec!r} is not one of {sorted(MOVERS)} and is not a "
            "'package.module:ClassName' path"
        )
    module_name, _, class_name = key.partition(":")
    import importlib

    try:
        module = importlib.import_module(module_name)
    except ImportError as e:
        raise ValueError(
            f"position_mover {spec!r}: cannot import {module_name!r} ({e})"
        ) from e
    cls = getattr(module, class_name, None)
    if (
        cls is None
        or not (isinstance(cls, type) and issubclass(cls, PositionMover))
        or inspect.isabstract(cls)
    ):
        raise ValueError(
            f"position_mover {spec!r}: {class_name!r} in {module_name!r} is not a "
            "concrete PositionMover subclass"
        )
    return cls

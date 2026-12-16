from __future__ import annotations

import logging
import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from pymmcore_plus import CMMCorePlus

from .core_interface import MicroscopeCoreInterface

logger = logging.getLogger(__name__)


@contextmanager
def _working_dir(path: Path | None) -> Iterator[None]:
    """Run the block with ``path`` as the working folder (None: unchanged)."""
    if path is None:
        yield
        return
    before = Path.cwd()
    if Path(path).resolve() != before.resolve():
        logger.info(f"loading the devices with working folder {path}")
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(before)


class RealMicroscopeCore(MicroscopeCoreInterface):
    """
    Delegates everything to an internal CMMCorePlus.
    """

    def __init__(
        self,
        parallel_device_initialization: bool = True,
        device_working_dir: str | None = None,
    ):
        self._core = CMMCorePlus()
        # None: the MicroManager folder; ".": the process's own working folder
        self.device_working_dir = device_working_dir
        if not parallel_device_initialization:
            # MMCore initializes adapter modules in parallel threads by default;
            # serial initialization follows the order of the .cfg, which two
            # adapters sharing one vendor library (two DMDs) can depend on
            self._core.enableFeature("ParallelDeviceInitialization", False)
            logger.info("MicroManager devices are initialized one at a time")

    def loadSystemConfiguration(self, configuration):
        configuration = Path(configuration).resolve()
        try:
            with _working_dir(self._device_dir()):
                self._core.loadSystemConfiguration(str(configuration))
        except Exception as e:
            if "interface" in str(e).lower():
                raise RuntimeError(f"{e}" + chr(10) + device_interface_hint()) from e
            raise
        # a pymmcore-plus that does not belong with the installed pymmcore
        # answers list-returning calls with None instead of a tuple; catch it
        # here, once, rather than in every caller
        groups = self._core.getAvailableConfigGroups()
        if groups is None:
            raise RuntimeError(
                "the microscope core returned None for getAvailableConfigGroups "
                "after loading the configuration: the installed pymmcore-plus and "
                f"pymmcore do not belong together ({versions_hint()}). Run "
                "`uv sync` in the repository to install the locked pair "
                "(pyproject.toml, [tool.uv])."
            )
        logger.info(f"microscope core: {versions_hint()}; {len(groups)} config groups")

    def _device_dir(self) -> Path | None:
        """
        The working folder while devices load: vendor adapters such as the
        Mightex Polygon look for their SDK folder in the working folder, which
        is the MicroManager folder when the GUI loads them but the experiment
        directory in a detached run.
        """
        chosen = getattr(self, "device_working_dir", None)
        if chosen == ".":
            return None
        if chosen is not None:
            return Path(chosen)
        search = getattr(self._core, "getDeviceAdapterSearchPaths", None)
        folders = [Path(p) for p in (search() if search else None) or ()]
        folders = [p for p in folders if p.is_dir()]
        # the folder that holds the device adapters (mmgr_dal_*) first
        for p in folders:
            if any(p.glob("mmgr_dal_*")):
                return p
        return folders[0] if folders else None

    def reloadDevice(self, label: str) -> None:
        """
        Unload one device and load and initialize it again, with the working
        folder the configuration was loaded with. For a device whose link has
        stopped working while its calls still return (the Mightex Polygon
        after ``USB Write error``). A device without pre-initialization
        properties only: none are set again.
        """
        core = self._core
        library, name = core.getDeviceLibrary(label), core.getDeviceName(label)
        was_slm = core.getSLMDevice() == label
        core.unloadDevice(label)
        with _working_dir(self._device_dir()):
            core.loadDevice(label, library, name)
            core.initializeDevice(label)
        if was_slm:
            core.setProperty("Core", "SLM", label)

    def getSLMDevice(self) -> str:
        return self._core.getSLMDevice()

    def getSLMHeight(self, device: str) -> int:
        return self._core.getSLMHeight(device)

    def getSLMWidth(self, device: str) -> int:
        return self._core.getSLMWidth(device)

    def setSLMImage(self, device: str, image: Any) -> None:
        self._core.setSLMImage(device, image)

    # Config/device properties
    def setConfig(self, group: str, config: str) -> None:
        self._core.setConfig(group, config)

    def setProperty(self, label: str, name: str, value: Any) -> None:
        self._core.setProperty(label, name, value)

    def getProperty(self, label: str, name: str) -> str:
        return self._core.getProperty(label, name)

    def getAllowedPropertyValues(self, device: str, prop_name: str) -> Sequence[str]:
        return self._core.getAllowedPropertyValues(device, prop_name)

    def describe(self) -> str:
        return self._core.describe()

    def setFocusDevice(self, label: str) -> None:
        self._core.setFocusDevice(label)

    def getAvailableConfigGroups(self) -> Sequence[str]:
        return self._core.getAvailableConfigGroups()

    def getConfigGroupObject(self, group: str, include_read_only: bool = False):
        return self._core.getConfigGroupObject(group, include_read_only)

    # Camera-related
    def getCameraDevice(self) -> str:
        return self._core.getCameraDevice()

    def setExposure(self, exposure_ms: float) -> None:
        self._core.setExposure(exposure_ms)

    def getExposure(self) -> float:
        return float(self._core.getExposure())

    def snapImage(self) -> None:
        self._core.snapImage()

    def getImage(self) -> Any:
        return self._core.getImage()

    def startSequenceAcquisition(
        self, num_images: int, interval_ms: float, stop_on_overflow: bool
    ) -> None:
        self._core.startSequenceAcquisition(
            int(num_images), float(interval_ms), bool(stop_on_overflow)
        )

    def isSequenceRunning(self) -> bool:
        return bool(self._core.isSequenceRunning())

    def stopSequenceAcquisition(self) -> None:
        self._core.stopSequenceAcquisition()

    def getRemainingImageCount(self) -> int:
        return int(self._core.getRemainingImageCount())

    def popNextImage(self) -> Any:
        return self._core.popNextImage()

    def clearCircularBuffer(self) -> None:
        self._core.clearCircularBuffer()

    def unloadAllDevices(self) -> None:
        """Release every device (before [hooks] on_exit, which may need them)."""
        self._core.unloadAllDevices()

    def getShutterDevice(self) -> str:
        return self._core.getShutterDevice()

    def setShutterOpen(self, state: bool, label: str | None = None) -> None:
        if label:
            self._core.setShutterOpen(str(label), bool(state))
        else:
            self._core.setShutterOpen(bool(state))

    def waitForDevice(self, label: str) -> None:
        self._core.waitForDevice(label)

    def getPixelSizeUm(self) -> float:
        return self._core.getPixelSizeUm()

    def getROI(self):
        return self._core.getROI()

    def setROI(self, x: int, y: int, width: int, height: int) -> None:
        self._core.setROI(int(x), int(y), int(width), int(height))

    # Stage/focus/positioning
    def getXYPosition(self) -> tuple[float, float]:
        x, y = self._core.getXYPosition()
        return float(x), float(y)

    def getZPosition(self) -> float:
        return self._core.getZPosition()

    def setPosition(self, z: float) -> None:
        self._core.setPosition(z)

    def setXYPosition(self, x: float, y: float) -> None:
        self._core.setXYPosition(x, y)

    def setAutoFocusOffset(self, offset: float) -> None:
        self._core.setAutoFocusOffset(offset)

    def getAutoFocusOffset(self) -> float:
        return float(self._core.getAutoFocusOffset())

    def getXYStageDevice(self) -> str:
        return self._core.getXYStageDevice()

    # Synchronization
    def waitForSystem(self) -> None:
        self._core.waitForSystem()


def versions_hint() -> str:
    import importlib.metadata as md

    def v(name):
        try:
            return md.version(name)
        except Exception:
            return "?"

    return (
        f"pymmcore {v('pymmcore')}, pymmcore-plus {v('pymmcore-plus')}, "
        f"device interface {device_interface()}"
    )


def device_interface() -> int | None:
    """The Micro-Manager device interface version this pymmcore was built for."""
    try:
        import pymmcore

        return int(pymmcore.__version__.split(".")[3])
    except Exception:
        return None


def device_interface_hint() -> str:
    di = device_interface()
    return (
        f"pymmcore speaks Micro-Manager device interface {di}: every device "
        "adapter DLL it loads must be built for the same interface. Install a "
        "Micro-Manager build of that interface (or the vendor's matching adapter), "
        "or change the pymmcore pin (see pyproject.toml, [tool.uv])."
    )

    # SLM-related

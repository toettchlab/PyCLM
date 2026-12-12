"""
The ``pyclm`` command.

::

    pyclm run <dir> [--config FILE] [--dry] [--gui] [--detached [--wait-s S]] [--no-check | --force]
    pyclm watch <dir> [--every-s S] [--once] [--images] [--on-flag CMD] [--then CMD]
    pyclm lag <dir> --order EXP [EXP ...] [--act] [--threshold-s S] [--rounds N]
    pyclm timing <dir> [--rounds N] [--config FILE] [--dry]
    pyclm pulse <dir> [--experiment NAME] [--position NAME] [--count N] [--ms MS] [--dry]
    pyclm pick <scout dir> --n WELL=N [WELL=N ...] [--channel C] [--min-gap-um UM]
    pyclm check <dir> [--config FILE] [--mm-config FILE] [--dry] [--fix]
    pyclm preview <dir> <experiment> (--image FILE | --snap) [--config FILE] [--out DIR] [--t N | --t A:B[:STEP]]
    pyclm export <dir> [channels ...] [--config FILE] [--movies [--fps N] [--scale X] [--split]]
    pyclm pack <dir> <destination> [--no-zip] [--checksums] [--force]
    pyclm pack --verify <copy> | --unpack <copy> <destination>
    pyclm stitch <dir> [--channel C] [--orientation O] [--every-s S]
    pyclm gui <dir> [--detached] [--snapshot PNG] [--position P] [--t T] [--hooks FILE]
    pyclm new <dir> [--template open-loop|closed-loop] [--name NAME] [--demo]

``pyclm <dir> [--dry] [--gui]`` (the form before Stage 5) still means ``run``.
Custom methods are loaded from ``methods`` in ``pyclm_config.toml`` and
from ``pyclm.methods`` entry points (:mod:`pyclm.methods`).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

COMMANDS = (
    "run",
    "check",
    "preview",
    "export",
    "gui",
    "new",
    "watch",
    "lag",
    "timing",
    "pulse",
    "pick",
    "pack",
    "stitch",
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pyclm", description="Closed-loop optogenetic microscopy experiments."
    )
    from . import __version__

    parser.add_argument("--version", action="version", version=f"pyclm {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="check an experiment directory, then run it")
    p.add_argument("directory", help="directory containing the experiment files")
    p.add_argument("--config", default=None, help="path to pyclm_config.toml")
    p.add_argument("--dry", action="store_true", help="run on the virtual microscope")
    p.add_argument(
        "--gui",
        action="store_true",
        help="open the live viewer (with --detached, in its own process as well)",
    )
    p.add_argument(
        "--detached",
        action="store_true",
        help="check, then start the run in its own process and return; closing "
        "this terminal or agent does not stop it (output in <dir>/detached.log)",
    )
    p.add_argument(
        "--wait-s",
        type=float,
        default=60.0,
        help="with --detached: wait up to this long for the run to get past "
        "loading the hardware, and report a crash at start-up (0: return at once)",
    )
    g = p.add_mutually_exclusive_group()
    g.add_argument("--no-check", action="store_true", help="skip the check")
    g.add_argument(
        "--force", action="store_true", help="run even if the check finds errors"
    )
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("check", help="report problems in an experiment directory")
    p.add_argument("directory")
    p.add_argument(
        "--fix",
        action="store_true",
        help="first rewrite old pattern-method names and arguments in the "
        "experiment TOMLs (originals kept as .toml.bak)",
    )
    p.add_argument("--config", default=None, help="path to pyclm_config.toml")
    p.add_argument(
        "--mm-config", default=None, help="MicroManager .cfg to check presets against"
    )
    p.add_argument(
        "--dry",
        action="store_true",
        help="also run two timepoints on the virtual microscope",
    )
    p.add_argument(
        "--pixel-size-um",
        type=float,
        default=None,
        help="unbinned camera pixel size, to compare a grid's spacing with camera_roi",
    )
    p.set_defaults(func=cmd_check)

    p = sub.add_parser(
        "preview",
        help="run one experiment's segmentation and pattern method on one image",
    )
    p.add_argument("directory")
    p.add_argument(
        "experiment", help="a position label (bar10.00) or a TOML stem (bar10)"
    )
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument(
        "--image",
        default=None,
        action="append",
        help="a TIF to use for every channel, or CHANNEL=TIF, repeated, one per "
        "channel (for a multi-channel segmentation: --image 545=a.tif --image 638=b.tif)",
    )
    src.add_argument("--snap", action="store_true", help="snap from the microscope")
    p.add_argument("--config", default=None, help="path to pyclm_config.toml")
    p.add_argument(
        "--out", default=None, help="output directory (default: <dir>/preview/<label>)"
    )
    p.add_argument(
        "--t",
        default="0",
        help="the timepoint to pretend it is, or start:stop[:step] for a series "
        "(0:240:5; the end is included)",
    )
    p.add_argument(
        "--pixel-size-um",
        type=float,
        default=None,
        help="pixel size of --image (default 1.0)",
    )
    p.set_defaults(func=cmd_preview)

    p = sub.add_parser("export", help="write ImageJ hyperstacks for finished outputs")
    p.add_argument("directory")
    p.add_argument(
        "channels", nargs="*", help="channels or groups to export (default: all)"
    )
    p.add_argument(
        "--config", default=None, help="pyclm_config.toml for older HDF5 files"
    )
    p.add_argument(
        "--movies",
        action="store_true",
        help="write MP4 preview movies to <dir>/movies instead of ImageJ stacks",
    )
    p.add_argument(
        "--fps", type=float, default=10.0, help="movie frames per second (10)"
    )
    p.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="movie size relative to the frames (1.0)",
    )
    p.add_argument(
        "--split",
        action="store_true",
        help="one movie per channel instead of side by side",
    )
    p.add_argument(
        "--no-pattern",
        action="store_true",
        help="leave the light pattern out of movies",
    )
    p.add_argument(
        "--no-outlines",
        action="store_true",
        help="leave segmentation outlines out of movies",
    )
    p.add_argument("--out", default=None, help="movie folder (default: <dir>/movies)")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser(
        "watch",
        help="follow a running (or finished) experiment directory and flag problems",
    )
    p.add_argument("directory")
    p.add_argument(
        "--every-s", type=float, default=60.0, help="seconds between checks (60)"
    )
    p.add_argument(
        "--once", action="store_true", help="check once, print, and exit (1 if flags)"
    )
    p.add_argument(
        "--images",
        action="store_true",
        help="also flag brightness, saturation and focus changes from the newest frames",
    )
    p.add_argument(
        "--late-s",
        type=float,
        default=None,
        help="flag an experiment this many seconds behind (default: one interval)",
    )
    p.add_argument(
        "--stale-min",
        type=float,
        default=10.0,
        help="flag a status.json not rewritten for this many minutes (10)",
    )
    p.add_argument(
        "--on-flag",
        default=None,
        help="a command to run when new flags appear (gets the flags file as its last argument)",
    )
    p.add_argument(
        "--quiet-min",
        type=float,
        default=30.0,
        help="minutes before --on-flag runs again for the same flag (30)",
    )
    p.add_argument(
        "--then",
        default=None,
        help="a command to run once the run is done and its files have settled",
    )
    p.add_argument(
        "--out", default=None, help="where flags are written (default: <dir>/watch)"
    )
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser(
        "lag",
        help="stop experiments, in an approved order, while a run keeps falling behind",
    )
    p.add_argument("directory")
    p.add_argument(
        "--order",
        nargs="+",
        required=True,
        help="experiments that may be stopped, first named first; no others are",
    )
    p.add_argument(
        "--act",
        action="store_true",
        help="write the stop commands; without it, only report what it would do",
    )
    p.add_argument(
        "--threshold-s",
        type=float,
        default=120.0,
        help="act only above this lag (default 120 s)",
    )
    p.add_argument(
        "--rounds",
        type=int,
        default=3,
        help="and only if the lag grew over this many rounds (default 3)",
    )
    p.add_argument(
        "--round-s",
        type=float,
        default=None,
        help="length of a round (default: the schedule's interval)",
    )
    p.add_argument("--poll-s", type=float, default=30.0, help="status reads (30 s)")
    p.add_argument(
        "--cooldown",
        type=int,
        default=2,
        help="rounds to wait after a stop before another (default 2)",
    )
    p.set_defaults(func=cmd_lag)

    p = sub.add_parser(
        "timing",
        help="time a visit to each position with the configured mover (no light)",
    )
    p.add_argument("directory")
    p.add_argument("--rounds", type=int, default=2, help="visits per position (2)")
    p.add_argument("--config", default=None, help="pyclm_config.toml")
    p.add_argument("--dry", action="store_true", help="on the virtual microscope")
    p.set_defaults(func=cmd_timing)

    p = sub.add_parser(
        "pulse",
        help="light pulses through the DMD at one position, to watch by eye",
    )
    p.add_argument("directory")
    p.add_argument("--experiment", default=None, help="whose stimulation presets")
    p.add_argument("--position", default=None, help="where (default: the experiment's)")
    p.add_argument("--count", type=int, default=5, help="pulses of each image (5)")
    p.add_argument("--ms", type=float, default=500.0, help="pulse length (500 ms)")
    p.add_argument("--gap-s", type=float, default=3.0, help="between pulses (3 s)")
    p.add_argument(
        "--settle-s",
        type=float,
        default=1.0,
        help="wait after a new DMD image before the first pulse (1 s)",
    )
    p.add_argument("--config", default=None, help="pyclm_config.toml")
    p.add_argument("--dry", action="store_true", help="on the virtual microscope")
    p.set_defaults(func=cmd_pulse)

    p = sub.add_parser(
        "pick",
        help="propose fields from a scout: confluent, evenly dense, apart",
    )
    p.add_argument("directory", help="the scout run's directory")
    p.add_argument(
        "--n",
        nargs="+",
        required=True,
        metavar="WELL=N",
        help="fields wanted per well (positions are named <well>.<anything>)",
    )
    p.add_argument(
        "--channel", default=None, help="the channel to blur (default: first)"
    )
    p.add_argument(
        "--min-gap-um",
        type=float,
        default=300.0,
        help="least edge-to-edge distance between picked fields (300 um)",
    )
    p.add_argument(
        "--min-confluence",
        type=float,
        default=0.9,
        help="least fraction of a field covered by tissue (0.9)",
    )
    p.add_argument("--orientation", default="identity", help="as for pyclm stitch")
    p.add_argument("--out", default=None, help="folder (default: <dir>/picks)")
    p.set_defaults(func=cmd_pick)

    p = sub.add_parser(
        "pack", help="copy a finished run as a few zip files, with a checked manifest"
    )
    p.add_argument("directory", help="the run, or the copy with --verify / --unpack")
    p.add_argument("destination", nargs="?", default=None)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--verify", action="store_true", help="check a copy against its manifest"
    )
    mode.add_argument(
        "--unpack",
        action="store_true",
        help="check a packed copy, then unpack it into <destination>/<run>",
    )
    p.add_argument(
        "--no-zip",
        action="store_true",
        help="copy file by file instead of zipping folders",
    )
    p.add_argument(
        "--checksums",
        action="store_true",
        help="also hash every file (about twice as slow)",
    )
    p.add_argument(
        "--keep-exports",
        action="store_true",
        help="also copy the ImageJ exports (they duplicate the stores)",
    )
    p.add_argument(
        "--force",
        action="store_true",
        help="copy even if the run does not say done or its files are still changing",
    )
    p.set_defaults(func=cmd_pack)

    p = sub.add_parser(
        "stitch",
        help="draw every position's newest frame where the stage was, in one image",
    )
    p.add_argument("directory")
    p.add_argument(
        "--channel", default=None, help="channel to draw (default: the first)"
    )
    p.add_argument(
        "--orientation",
        default="identity",
        choices=(
            "identity",
            "flip_ud",
            "flip_lr",
            "rot90",
            "rot180",
            "rot270",
            "transpose",
        ),
        help="how each camera frame is turned before it is placed (identity)",
    )
    p.add_argument(
        "--every-s",
        type=float,
        default=None,
        help="redraw this often until the run is done (default: once)",
    )
    p.add_argument(
        "--max-px", type=int, default=3000, help="longest side of the image (3000)"
    )
    p.add_argument(
        "--out", default=None, help="output folder (default: <dir>/stitched)"
    )
    p.set_defaults(func=cmd_stitch)

    p = sub.add_parser("gui", help="open the live viewer on an experiment directory")
    p.add_argument("directory")
    p.add_argument(
        "--detached",
        action="store_true",
        help="open it in its own process and return; closing this terminal or "
        "agent does not close the window (output in <dir>/viewer.log)",
    )
    p.add_argument(
        "--snapshot",
        default=None,
        metavar="PNG",
        help="save what the viewer would show as an image and exit (no window)",
    )
    p.add_argument(
        "--whole-window",
        action="store_true",
        help="with --snapshot: the whole window (dock, minimap), not only the image",
    )
    p.add_argument("--position", default=None, help="position name or index")
    p.add_argument("--t", type=int, default=None, help="plan timepoint")
    p.add_argument(
        "--hooks", default=None, help="extra layers file (default: <dir>/viewer.py)"
    )
    p.add_argument(
        "--new-window",
        action="store_true",
        help="open even if a viewer is already open on this directory",
    )
    p.set_defaults(func=cmd_gui)

    p = sub.add_parser("new", help="create an experiment directory from a template")
    p.add_argument("directory")
    p.add_argument(
        "--template",
        default="closed-loop",
        choices=("open-loop", "closed-loop"),
        help="which template (default: closed-loop)",
    )
    p.add_argument(
        "--name", default="experiment", help="the experiment name (<name>.toml)"
    )
    p.add_argument(
        "--demo",
        action="store_true",
        help="a demo that runs on the virtual microscope: two experiments and "
        "synthetic images (ignores --template and --name)",
    )
    p.set_defaults(func=cmd_new)
    return parser


# --------------------------------------------------------------- commands
def cmd_run(args) -> int:
    if getattr(args, "detached", False):
        return _run_detached(args)
    from .check import CheckFailed
    from .gui import GuiUnavailable
    from .lock import RunLocked
    from .methods import MethodLoadError
    from .run_pyclm import run_pyclm

    try:
        run_pyclm(
            Path(args.directory),
            args.config,
            dry=args.dry,
            gui=args.gui,
            check=not args.no_check,
            force=args.force,
        )
    except CheckFailed as e:
        print(str(e))
        return 1
    except (GuiUnavailable, MethodLoadError, RunLocked) as e:
        print(f"error: {e}")
        return 1
    return 0


def _run_detached(args) -> int:
    from .check import check_directory
    from .detach import launch

    directory = Path(args.directory)
    if args.gui:
        from .gui import GuiUnavailable, require_gui

        try:
            require_gui()
        except GuiUnavailable as e:
            print(f"error: {e}")
            return 1
    if not args.dry:
        from .lock import RunLocked, holder, lock_path

        current = holder()
        if current is not None:
            print(f"error: {RunLocked(current, lock_path())}")
            return 1
    if not args.no_check:
        report = check_directory(directory, args.config)
        print(report.text())
        if report.errors and not args.force:
            print("not started: fix the errors above, or add --force")
            return 1
    started = launch(directory, args.config, dry=args.dry)
    print(started.text())
    wait_s = float(getattr(args, "wait_s", 0) or 0)
    if wait_s > 0:
        from .detach import wait_for_start

        check = wait_for_start(started, wait_s)
        print(check.text())
        if check.state == "exited":
            return 1
    if args.gui:
        _open_viewer_detached(directory)
    return 0


def _open_viewer_detached(directory: Path, extra: list[str] = ()) -> None:
    from .detach import VIEWER_LOG_NAME, launch_viewer
    from .gui import instance

    rec = None if "--new-window" in extra else instance.running(directory)
    if rec:
        print(f"the viewer is already open (pid {rec.get('pid')})")
        return
    pid = launch_viewer(directory, extra)
    print(f"opened the viewer in its own process (pid {pid})")
    print(f"  console output: {Path(directory).resolve() / VIEWER_LOG_NAME}")


def cmd_watch(args) -> int:
    from .watch import WatchSettings, watch

    settings = WatchSettings(
        every_s=args.every_s,
        images=args.images,
        late_s=args.late_s,
        stale_min=args.stale_min,
        on_flag=args.on_flag,
        quiet_min=args.quiet_min,
        then=args.then,
        out=Path(args.out) if args.out else None,
    )
    return watch(Path(args.directory), settings, once=args.once)


def cmd_lag(args) -> int:
    from .lag import LagSettings, run_lag

    settings = LagSettings(
        order=list(args.order),
        act=args.act,
        threshold_s=args.threshold_s,
        rounds=args.rounds,
        round_s=args.round_s,
        poll_s=args.poll_s,
        cooldown=args.cooldown,
    )
    return run_lag(Path(args.directory), settings)


def cmd_timing(args) -> int:
    from .lock import RunLocked
    from .scope_tools import time_visits

    try:
        time_visits(Path(args.directory), args.config, args.rounds, args.dry)
    except RunLocked as e:
        print(f"error: {e}")
        return 1
    return 0


def cmd_pulse(args) -> int:
    from .lock import RunLocked
    from .scope_tools import light_pulses

    try:
        light_pulses(
            Path(args.directory),
            experiment=args.experiment,
            position=args.position,
            config_path=args.config,
            count=args.count,
            ms=args.ms,
            gap_s=args.gap_s,
            settle_s=args.settle_s,
            dry=args.dry,
        )
    except RunLocked as e:
        print(f"error: {e}")
        return 1
    return 0


def cmd_pick(args) -> int:
    from .pick import pick

    wanted = {}
    for item in args.n:
        well, _, n = item.partition("=")
        if not n.isdigit():
            print(f"error: --n takes WELL=N, not {item!r}")
            return 2
        wanted[well] = int(n)
    result = pick(
        Path(args.directory),
        wanted,
        channel=args.channel,
        min_gap_um=args.min_gap_um,
        min_confluence=args.min_confluence,
        orientation=args.orientation,
        out=Path(args.out) if args.out else None,
    )
    return 0 if not result["short"] else 1


def cmd_check(args) -> int:
    from .check import check_directory

    if getattr(args, "fix", False):
        from .fix import fix_directory

        for result in fix_directory(Path(args.directory)):
            for change in result.changes:
                print(f"fixed   {result.path.name} {change}")
            for problem in result.problems:
                print(f"skipped {result.path.name} {problem}")
            if result.written:
                print(
                    f"wrote   {result.path.name} (was saved as {result.path.name}.bak)"
                )
        print()

    report = check_directory(
        Path(args.directory),
        args.config,
        mm_config=args.mm_config,
        dry=args.dry,
        pixel_size_um=args.pixel_size_um,
    )
    print(report.text())
    return 0 if report.ok else 1


def cmd_preview(args) -> int:
    from .methods import MethodLoadError
    from .preview import parse_timepoints, preview

    try:
        timepoints = parse_timepoints(args.t)
        image = _preview_images(args.image)
    except ValueError as e:
        print(f"error: {e}")
        return 1
    try:
        result = preview(
            Path(args.directory),
            args.experiment,
            image=image,
            snap=args.snap,
            config_path=args.config,
            out_dir=args.out,
            t=timepoints if len(timepoints) > 1 else timepoints[0],
            pixel_size_um=args.pixel_size_um,
        )
    except MethodLoadError as e:
        print(f"error: {e}")
        return 1
    print(result.text())
    return 0


def cmd_export(args) -> int:
    from . import io as pyclm_io
    from .convert_hdf5s import find_affine_transform

    directory = Path(args.directory)
    wanted = set(args.channels)
    if getattr(args, "movies", False):
        return _export_movies(directory, list(args.channels), args)
    fallback = find_affine_transform(directory, args.config)
    written = []
    for path in pyclm_io.find_experiments(directory):
        with pyclm_io.open(path) as exp:
            groups = None
            if wanted:
                groups = [
                    name
                    for name, g in exp.groups.items()
                    if name in wanted
                    or any(c in wanted for c in g.channels)
                    or ("stim" in wanted and g.name == "stim_aq")
                ]
            affine = (
                exp.affine_transform if exp.affine_transform is not None else fallback
            )
            written += pyclm_io.export_imagej(exp, groups=groups, affine=affine)
    print(f"exported {len(written)} stack(s)")
    for path in written:
        print(f"  {path}")
    return 0


def _export_movies(directory: Path, channels: list[str], args) -> int:
    from . import io as pyclm_io
    from .io.movies import export_movies

    out = Path(args.out) if args.out else directory / "movies"
    written = []
    for path in pyclm_io.find_experiments(directory):
        with pyclm_io.open(path) as exp:
            made = export_movies(
                exp,
                out,
                channels=channels or None,
                scale=args.scale,
                fps=args.fps,
                pattern=not args.no_pattern,
                outlines=not args.no_outlines,
                split=args.split,
            )
            if not made:
                print(f"  {exp.name}: nothing imaged, no movie")
            written += made
    print(f"wrote {len(written)} movie(s)")
    for path in written:
        print(f"  {path}")
    return 0


def cmd_pack(args) -> int:
    from .pack import pack, unpack, verify

    if args.verify:
        problems = verify(Path(args.directory), hashes=args.checksums)
        if problems:
            print("COPY IS NOT GOOD:\n  " + "\n  ".join(problems[:50]))
            return 1
        print(f"copy verified: {args.directory}")
        return 0
    if args.destination is None:
        print("error: give a destination folder")
        return 2
    if args.unpack:
        return unpack(
            Path(args.directory), Path(args.destination), checksums=args.checksums
        )
    return pack(
        Path(args.directory),
        Path(args.destination),
        zip_folders=not args.no_zip,
        checksums=args.checksums,
        force=args.force,
        skip_exports=not args.keep_exports,
    )


def cmd_stitch(args) -> int:
    from .stitch import stitch

    return stitch(
        Path(args.directory),
        every_s=args.every_s,
        out=Path(args.out) if args.out else None,
        channel=args.channel,
        orientation=args.orientation,
        max_px=args.max_px,
    )


def cmd_gui(args) -> int:
    from .gui import GuiUnavailable, require_gui

    try:
        require_gui()
    except GuiUnavailable as e:
        print(f"error: {e}")
        return 1
    extra: list[str] = []
    for flag in ("snapshot", "position", "t", "hooks"):
        value = getattr(args, flag, None)
        if value is not None:
            extra += [f"--{flag}", str(value)]
    if getattr(args, "new_window", False):
        extra.append("--new-window")
    if getattr(args, "whole_window", False):
        extra.append("--whole-window")
    if getattr(args, "detached", False) and not getattr(args, "snapshot", None):
        _open_viewer_detached(Path(args.directory), extra)
        return 0

    from .gui.gui_controller import main as gui_main

    return gui_main([args.directory, *extra])


def cmd_new(args) -> int:
    if args.demo:
        from .demo import create_demo

        written = create_demo(Path(args.directory))
        print(f"created the demo in {args.directory}")
        for path in written:
            print(f"  {path.name}")
        print(f"try: pyclm run {args.directory} --dry   (add --gui to watch)")
        return 0
    from .templates import create

    written = create(Path(args.directory), args.template, args.name)
    print(f"created {args.template} experiment in {args.directory}")
    for path in written:
        print(f"  {path.name}")
    print("edit the files, then: pyclm check " + args.directory)
    return 0


def _preview_images(values: list[str] | None):
    """``--image`` values: one path for every channel, or ``CHANNEL=path`` per channel."""
    if not values:
        return None
    pairs = [v.split("=", 1) for v in values if "=" in v]
    if not pairs:
        if len(values) > 1:
            raise ValueError("several --image values must each be CHANNEL=TIF")
        return values[0]
    if len(pairs) != len(values):
        raise ValueError("mix of --image TIF and --image CHANNEL=TIF; use one form")
    return {channel: path for channel, path in pairs}


def main(argv: list[str] | None = None) -> int:
    from .console import utf8_console

    utf8_console()
    argv = list(sys.argv[1:] if argv is None else argv)
    # the pre-Stage-5 form: pyclm <dir> [--dry] [--gui] [--config X]
    if argv and argv[0] not in COMMANDS and not argv[0].startswith("-"):
        argv = ["run", *argv]
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())

"""Product identity: version, publisher and the generated app icon.

One module so the version number lives in exactly one place - the API's
OpenAPI title, the tray tooltip, the About dialog, the PyInstaller build and
the Inno Setup installer all read it from here rather than each hardcoding
their own copy that quietly drifts.

The *assistant's* name stays configurable (``assistant.display_name`` in
settings) - that is what the user calls it. This module is the *product*
identity, which does not change when someone renames their assistant.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    from PIL.Image import Image

__all__ = [
    "APP_ID",
    "COPYRIGHT",
    "DESCRIPTION",
    "PRODUCT_NAME",
    "PUBLISHER",
    "VERSION",
    "VERSION_TUPLE",
    "about_text",
    "build_app_icon",
    "build_state_icon",
    "icon_path",
    "write_ico",
]

#: Product version.  Single source of truth - see the module docstring.
VERSION = "1.0.0"

#: Windows FILEVERSION/PRODUCTVERSION want a 4-part tuple.
VERSION_TUPLE = (1, 0, 0, 0)

PRODUCT_NAME = "Friday"
PUBLISHER = "Friday"
DESCRIPTION = "Local voice controlled assistant for Windows development workflows."
COPYRIGHT = "Local-only. No cloud, no telemetry."

#: Inno Setup AppId - stable across versions so upgrades replace rather than
#: install side by side.  Generated once; never change it for this product.
#: Stored brace-wrapped, exactly as it appears in the installed registry key;
#: ``installer.iss`` escapes the leading brace for Inno's own parser.
APP_ID = "{B3F2A7E4-9C21-4D68-8E3A-1F5C7D904A62}"

#: Where the generated .ico is cached for the build to pick up.
_ICON_RELATIVE = Path("assets") / "friday.ico"

# The orb, as flat colour stops - the same cyan -> indigo -> violet ramp the
# dashboard's Orb component uses, so the tray icon and the UI match.
_RING_OUTER = (34, 211, 238, 255)
_RING_INNER = (129, 110, 247, 255)
_CORE = (186, 240, 253, 255)
_BACKDROP = (8, 11, 20, 255)

# Per assistant-state ring/core colours - the same palette as the dashboard
# Orb component's STATES table, so the tray glyph and the UI agree.
_STATE_COLOURS: dict[str, tuple[tuple[int, int, int, int], tuple[int, int, int, int]]] = {
    "idle": (_RING_OUTER, _CORE),
    "listening": ((34, 211, 238, 255), (165, 243, 252, 255)),
    "thinking": ((168, 85, 247, 255), (221, 196, 253, 255)),
    "executing": ((99, 102, 241, 255), (199, 210, 254, 255)),
    "speaking": ((96, 165, 250, 255), (191, 219, 254, 255)),
    "conversation": ((52, 211, 153, 255), (167, 243, 208, 255)),
    "offline": ((71, 85, 105, 255), (148, 163, 184, 255)),
}
#: States that get a rotating highlight; idle/offline stay perfectly still.
_ANIMATED_STATES = frozenset(
    {"listening", "thinking", "executing", "speaking", "conversation"}
)
_ERROR_BADGE = (244, 63, 94, 255)


def build_app_icon(size: int = 256) -> Image:
    """Render the Friday orb at *size* px, as an RGBA image.

    Generated rather than shipped as a binary asset: there is no file to go
    missing from a build, and every icon size is crisp because each is drawn
    at its own resolution instead of being resampled from one bitmap.
    """
    from PIL import Image as PILImage
    from PIL import ImageDraw

    # Supersample, then downscale once - cheap antialiasing without pulling in
    # a vector renderer.
    scale = 4
    box = size * scale
    image = PILImage.new("RGBA", (box, box), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    pad = box * 0.06
    # Dark disc, so the orb reads against both light and dark taskbars.
    draw.ellipse((pad, pad, box - pad, box - pad), fill=_BACKDROP)

    # Two concentric rings, outer cyan to inner indigo.
    for fraction, colour in ((0.10, _RING_OUTER), (0.19, _RING_INNER)):
        inset = box * fraction
        draw.ellipse(
            (inset, inset, box - inset, box - inset),
            outline=colour,
            width=int(box * 0.055),
        )

    # Glowing core.
    core = box * 0.36
    draw.ellipse((core, core, box - core, box - core), fill=_CORE)

    return image.resize((size, size), PILImage.LANCZOS)


def build_state_icon(
    state: str, *, size: int = 64, frame: int = 0, error: bool = False
) -> Image:
    """Render the orb tinted for *state* - the tray icon's live indicator.

    ``frame`` advances a bright highlight sweep around the ring for the
    "something is happening" states (see ``_ANIMATED_STATES``); idle and
    offline render one still frame regardless of ``frame``, per "animate
    only while active". ``error=True`` overlays a small red badge - a
    just-failed command, shown for a few seconds regardless of the state
    underneath.
    """
    from PIL import Image as PILImage
    from PIL import ImageDraw

    ring, core_colour = _STATE_COLOURS.get(state, _STATE_COLOURS["idle"])

    scale = 4
    box = size * scale
    image = PILImage.new("RGBA", (box, box), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    pad = box * 0.06
    draw.ellipse((pad, pad, box - pad, box - pad), fill=_BACKDROP)

    inset = box * 0.10
    draw.ellipse(
        (inset, inset, box - inset, box - inset), outline=ring, width=int(box * 0.055)
    )

    if state in _ANIMATED_STATES:
        # A bright sweep advancing with `frame` reads as a rotating
        # highlight without needing a real conic gradient.
        sweep_inset = box * 0.10
        start = (frame * 45) % 360
        draw.arc(
            (sweep_inset, sweep_inset, box - sweep_inset, box - sweep_inset),
            start=start,
            end=start + 70,
            fill=(255, 255, 255, 235),
            width=int(box * 0.07),
        )

    if state == "conversation":
        # The one state that reads as a steady halo rather than a spinner.
        halo_inset = box * 0.02
        draw.ellipse(
            (halo_inset, halo_inset, box - halo_inset, box - halo_inset),
            outline=(52, 211, 153, 130),
            width=int(box * 0.03),
        )

    core = box * 0.36
    draw.ellipse((core, core, box - core, box - core), fill=core_colour)

    if error:
        badge = box * 0.30
        draw.ellipse(
            (box - badge, box - badge, box, box),
            fill=_ERROR_BADGE,
            outline=_BACKDROP,
            width=int(box * 0.02),
        )

    return image.resize((size, size), PILImage.LANCZOS)


def icon_path(root: Path | None = None) -> Path:
    """Absolute path to the generated ``.ico`` (may not exist yet)."""
    base = root or Path(__file__).resolve().parent.parent
    return base / _ICON_RELATIVE


def write_ico(target: Path | None = None) -> Path:
    """Write a multi-resolution ``.ico`` for the exe, window and installer.

    Windows picks the size it needs from the bundle, so all the usual ones
    are included; each is drawn at its own resolution by
    :func:`build_app_icon` rather than resampled from a single bitmap.
    """
    destination = target or icon_path()
    destination.parent.mkdir(parents=True, exist_ok=True)

    sizes = (16, 24, 32, 48, 64, 128, 256)
    largest = build_app_icon(256)
    largest.save(
        destination,
        format="ICO",
        sizes=[(s, s) for s in sizes],
        append_images=[build_app_icon(s) for s in sizes if s != 256],
    )
    return destination


def about_text(assistant_name: str = PRODUCT_NAME) -> str:
    """The About dialog body.  Names the assistant as the user renamed it."""
    lines = [
        f"{PRODUCT_NAME} {VERSION}",
        "",
        DESCRIPTION,
        "",
        f"Assistant name: {assistant_name}",
        "Everything runs locally: speech, planning, memory and learning.",
        "No cloud storage, no telemetry, no external APIs.",
    ]
    return "\n".join(lines)

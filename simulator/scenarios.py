"""
Scenario catalogue.

A scenario = a test piece (outline polygon in the x/depth plane, extruded along z) + a set of
defects + sensible default probe / screen settings.  This mirrors what the VB6 app builds from its
menu options (plate, step wedge, weld preps, hidden defects ...).

All lengths are millimetres.  x runs along the piece, depth (y) is measured down from the
scanning surface, z runs along the weld / scan axis.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .engine import Circle, Segment


@dataclass(frozen=True)
class Defect:
    id: str
    name: str
    kind: str  # "planar" | "circle"
    geometry: dict  # planar: {"x1","y1","x2","y2"}   circle: {"cx","cy","r"}
    reflectivity: float = 1.0
    z_range: tuple[float, float] | None = None
    description: str = ""

    def segments(self) -> list:
        if self.kind == "planar":
            g = self.geometry
            return [Segment(g["x1"], g["y1"], g["x2"], g["y2"], self.reflectivity, self.id, "defect", self.z_range)]
        g = self.geometry
        return [Circle(g["cx"], g["cy"], g["r"], self.reflectivity, self.id, "defect", self.z_range)]

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "geometry": self.geometry,
            "z_range": list(self.z_range) if self.z_range else None,
            "description": self.description,
        }


@dataclass(frozen=True)
class Scenario:
    id: str
    name: str
    description: str
    width: float  # x extent
    length: float  # z extent (scan axis)
    outline: list[tuple[float, float]]  # polygon, starting top-left, top edge first
    defects: list[Defect] = field(default_factory=list)
    weld_zone: list[tuple[float, float]] | None = None
    default_probe: dict = field(default_factory=dict)
    default_screen: dict = field(default_factory=dict)

    @property
    def thickness(self) -> float:
        return max(y for _, y in self.outline)

    def segments(self) -> list[Segment]:
        segs: list[Segment] = []
        n = len(self.outline)
        for i in range(n):
            (x1, y1), (x2, y2) = self.outline[i], self.outline[(i + 1) % n]
            if y1 == y2 == 0:
                kind = "top"
            elif y1 == y2:
                kind = "bottom"
            else:
                kind = "outline"
            segs.append(Segment(x1, y1, x2, y2, 1.0, None, kind))
        for d in self.defects:
            segs.extend(d.segments())
        return segs

    def summary(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "thickness_mm": self.thickness,
            "width_mm": self.width,
            "length_mm": self.length,
            "defect_count": len(self.defects),
        }

    def detail(self, hide_defects: bool = False) -> dict:
        d = self.summary()
        d.update(
            {
                "outline": [list(p) for p in self.outline],
                "weld_zone": [list(p) for p in self.weld_zone] if self.weld_zone else None,
                "probe_limits": {"x": [0, self.width], "z": [0, self.length]},
                "default_probe": self.default_probe,
                "default_screen": self.default_screen,
                "defects_hidden": hide_defects,
                "defects": [] if hide_defects else [x.to_dict() for x in self.defects],
                "coordinate_system": "x along the piece, depth down from the scanning surface (y), "
                "z along the scan axis. All mm.",
            }
        )
        return d


def _rect(width: float, thickness: float) -> list[tuple[float, float]]:
    return [(0, 0), (width, 0), (width, thickness), (0, thickness)]


def _step_wedge_outline() -> list[tuple[float, float]]:
    """VB6 draw_stepwedge: 10 steps of 2.5 mm, 25 mm (left) down to 2.5 mm (right), 20 mm wide each."""
    n, step_w, step_t = 10, 20.0, 2.5
    pts: list[tuple[float, float]] = [(0.0, 0.0), (n * step_w, 0.0)]
    for i in range(n):
        t = (i + 1) * step_t
        pts += [(n * step_w - i * step_w, t), (n * step_w - (i + 1) * step_w, t)]
    return pts  # ends at (0, 25); the polygon closes up the left edge


def _single_v_weld(width=240.0, thickness=20.0, centre=120.0, root_gap=3.0, bevel_deg=30.0):
    off = thickness * math.tan(math.radians(bevel_deg))
    left_top, right_top = centre - root_gap / 2 - off, centre + root_gap / 2 + off
    left_root, right_root = centre - root_gap / 2, centre + root_gap / 2
    zone = [(left_top, 0), (right_top, 0), (right_root, thickness), (left_root, thickness)]
    return zone, (left_top, left_root, right_top, right_root)


_WELD_ZONE, (_LT, _LR, _RT, _RR) = _single_v_weld()


def _on_left_face(depth):  # x of the left fusion face at a given depth
    return _LT + (_LR - _LT) * depth / 20.0


def _on_right_face(depth):
    return _RT + (_RR - _RT) * depth / 20.0


SCENARIOS: dict[str, Scenario] = {
    s.id: s
    for s in [
        Scenario(
            id="plate-backwall",
            name="Clean 25 mm plate (backwall echoes)",
            description="Defect-free steel plate. Use a 0 degree probe: the backwall echo sits at 25 mm "
            "with multiples at 50, 75 and 100 mm. Good first scenario for calibrating the screen.",
            width=200,
            length=200,
            outline=_rect(200, 25),
            default_probe={"x": 100, "z": 100, "angle": 0, "direction": "right", "frequency_mhz": 5.0, "diameter_mm": 10.0},
            default_screen={"range_mm": 100, "delay_mm": 0, "gain_db": 0},
        ),
        Scenario(
            id="plate-lamination",
            name="25 mm plate with a lamination",
            description="A lamination 10 mm below the surface. Over it the backwall echo drops and an echo "
            "appears at 10 mm; off it the plate looks clean.",
            width=200,
            length=200,
            outline=_rect(200, 25),
            defects=[
                Defect(
                    "lamination",
                    "Lamination",
                    "planar",
                    {"x1": 70, "y1": 10, "x2": 130, "y2": 10},
                    reflectivity=0.95,
                    z_range=(50, 150),
                    description="Laminar flaw parallel to the surface, 60 mm wide, 100 mm long.",
                )
            ],
            default_probe={"x": 100, "z": 100, "angle": 0, "direction": "right", "frequency_mhz": 5.0, "diameter_mm": 10.0},
            default_screen={"range_mm": 100, "delay_mm": 0, "gain_db": 0},
        ),
        Scenario(
            id="step-wedge",
            name="Step wedge (2.5 - 25 mm)",
            description="Ten steps from 25 mm down to 2.5 mm, as in the VB simulator's step wedge. "
            "Slide the probe along x and watch the backwall echo walk across the screen.",
            width=200,
            length=100,
            outline=_step_wedge_outline(),
            default_probe={"x": 10, "z": 50, "angle": 0, "direction": "right", "frequency_mhz": 5.0, "diameter_mm": 6.0},
            default_screen={"range_mm": 50, "delay_mm": 0, "gain_db": 0},
        ),
        Scenario(
            id="sdh-block",
            name="40 mm calibration block with side-drilled holes",
            description="Three 3 mm side-drilled holes at 10, 20 and 30 mm depth, staggered along x. "
            "Ideal for building a DAC curve with 45/60/70 degree angle probes.",
            width=150,
            length=100,
            outline=_rect(150, 40),
            defects=[
                Defect("sdh_10", "SDH @ 10 mm", "circle", {"cx": 40, "cy": 10, "r": 1.5}, 1.0),
                Defect("sdh_20", "SDH @ 20 mm", "circle", {"cx": 75, "cy": 20, "r": 1.5}, 1.0),
                Defect("sdh_30", "SDH @ 30 mm", "circle", {"cx": 110, "cy": 30, "r": 1.5}, 1.0),
            ],
            default_probe={"x": 20, "z": 50, "angle": 45, "direction": "right", "frequency_mhz": 4.0, "diameter_mm": 10.0},
            default_screen={"range_mm": 100, "delay_mm": 0, "gain_db": 12},
        ),
        Scenario(
            id="weld-single-v",
            name="20 mm single-V butt weld with defects",
            description="Ground-flush single-V weld (60 degree included angle). Contains lack of fusion on "
            "both bevels, slag, porosity and a root crack, each only a few tens of mm long in z. "
            "Scan from both sides with a 60 degree probe and sweep z to find them all.",
            width=240,
            length=200,
            outline=_rect(240, 20),
            weld_zone=_WELD_ZONE,
            defects=[
                Defect(
                    "lof_left",
                    "Lack of fusion (left bevel)",
                    "planar",
                    {"x1": _on_left_face(6), "y1": 6, "x2": _on_left_face(14), "y2": 14},
                    reflectivity=0.9,
                    z_range=(40, 100),
                    description="Lack of side-wall fusion, best seen from the RIGHT side with a 60 degree beam.",
                ),
                Defect(
                    "lof_right",
                    "Lack of fusion (right bevel)",
                    "planar",
                    {"x1": _on_right_face(3), "y1": 3, "x2": _on_right_face(10), "y2": 10},
                    reflectivity=0.9,
                    z_range=(150, 190),
                    description="Lack of side-wall fusion, best seen from the LEFT side.",
                ),
                Defect("slag", "Slag inclusion", "circle", {"cx": 121, "cy": 9, "r": 1.5}, 0.6, (20, 45), "Rounded, weak reflector."),
                Defect("porosity", "Porosity", "circle", {"cx": 118, "cy": 12, "r": 0.8}, 0.5, (125, 140), "Tiny gas pore."),
                Defect(
                    "root_crack",
                    "Root crack",
                    "planar",
                    {"x1": 120, "y1": 16.5, "x2": 120, "y2": 20},
                    reflectivity=0.9,
                    z_range=(70, 110),
                    description="Short, vertical, root-breaking crack. Gives a corner-trap echo.",
                ),
            ],
            default_probe={"x": 175, "z": 70, "angle": 60, "direction": "left", "frequency_mhz": 4.0, "diameter_mm": 10.0},
            default_screen={"range_mm": 100, "delay_mm": 0, "gain_db": 14},
        ),
    ]
}


def get(scenario_id: str) -> Scenario | None:
    return SCENARIOS.get(scenario_id)

"""
2-D ultrasonic A-scan engine (pure Python, no Django imports).

Ported in spirit from the VB6 "UTman" simulator (find_defect / Run_Leg / UT_display):

    * a fan of rays is fired from the probe (VB: ``For R = startfor To endfor``),
      weighted so the centre of the beam is strongest (VB: ``amplitude = Abs(startfor) - Abs(R)``)
    * rays reflect specularly off the sample outline and off defects and keep
      travelling (VB: ``Run_Leg`` recursion) so skips and corner traps appear naturally
    * whenever a ray returns to the probe it becomes an echo ``(beam path, amplitude)``
      (VB: ``ut(echo_count).bp / .amp``)
    * the echo list is drawn as the A-scan (VB: ``UT_display``)

Constants and formulas that come straight from the VB source:

    shear velocity       3200 m/s      (Constant_velocity_shear)
    compression velocity 5800 m/s      (Constant_velocity_comp)
    beam spread angle    asin(1.08 * wavelength / diameter)   (Cal_Halfangle_and_nearfield, "24 dB")
    near field           diameter^2 / (4 * wavelength)

Coordinates: x runs along the test piece (mm), y is DEPTH below the scanning surface
(mm, positive down), z is along the weld / scan axis (mm).  The beam lives in the x-y plane.

Known simplifications (documented for the frontend team in the README):
    * no mode conversion (VB: snellsLaw_find_Mode_Conversion) - every reflection keeps its wave mode
    * no wedge path / wedge delay - the sound path starts at the probe index point
    * defects are opaque (no shadowing/transmission through partial reflectors)
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

# --- constants taken from the VB6 source -------------------------------------------------------
VELOCITY_SHEAR = 3200.0  # m/s
VELOCITY_COMP = 5800.0  # m/s
BEAM_SPREAD_K = 1.08  # "24 dB" constant in Cal_Halfangle_and_nearfield

# --- engine tuning ------------------------------------------------------------------------------
N_RAYS = 121  # rays in the fan
MAX_BOUNCES = 14
EPS = 1e-9
AMPLITUDE_K = 2.5  # calibrates % full-screen-height (a 25 mm steel backwall ~ 80 % at 0 dB, 5 MHz / 10 mm)
ATTENUATION_NP_PER_MM = 0.0006  # mild steel attenuation, applied to the round-trip path
MIN_ECHO_PERCENT = 0.5  # drop echoes below this (before gain)
Y_TAPER_MM = 3.0  # how softly a defect fades out along the scan (z) axis


@dataclass(frozen=True)
class Segment:
    """A reflecting line segment in the x-y (cross-section) plane."""

    x1: float
    y1: float
    x2: float
    y2: float
    reflectivity: float = 1.0
    defect_id: str | None = None  # None for the sample outline
    kind: str = "outline"
    z_range: tuple[float, float] | None = None  # extent along the scan axis (None = full length)

    def __post_init__(self):
        dx, dy = self.x2 - self.x1, self.y2 - self.y1
        length = math.hypot(dx, dy)
        object.__setattr__(self, "length", length)
        # unit normal
        object.__setattr__(self, "nx", -dy / length if length else 0.0)
        object.__setattr__(self, "ny", dx / length if length else 0.0)


@dataclass(frozen=True)
class Circle:
    """
    A round reflector (side-drilled hole, pore, slag).  Modelled analytically as a cylinder that
    scatters straight back along the incoming ray - a polygon approximation has no facet square to
    the beam, so small holes would never echo.
    """

    cx: float
    cy: float
    r: float
    reflectivity: float = 1.0
    defect_id: str | None = None
    kind: str = "defect"
    z_range: tuple[float, float] | None = None


@dataclass
class Probe:
    x: float  # index point on the scanning surface (mm)
    z: float = 0.0  # position along the scan axis (mm)
    angle_deg: float = 0.0  # refracted angle in the test piece; 0 = straight beam
    direction: str = "right"  # which way an angle beam points: "right" (+x) or "left" (-x)
    frequency_mhz: float = 5.0
    diameter_mm: float = 10.0

    @property
    def mode(self) -> str:
        return "compression" if self.angle_deg < 1 else "shear"

    @property
    def velocity(self) -> float:
        return VELOCITY_COMP if self.mode == "compression" else VELOCITY_SHEAR

    @property
    def wavelength(self) -> float:
        return self.velocity / (self.frequency_mhz * 1000.0)  # mm

    @property
    def beam_spread_deg(self) -> float:
        """Fan edge half-angle (VB: BS_angle)."""
        s = min(BEAM_SPREAD_K * self.wavelength / self.diameter_mm, 0.99)
        return math.degrees(math.asin(s))

    @property
    def near_field(self) -> float:
        return self.diameter_mm**2 / (4.0 * self.wavelength)

    def axis(self) -> tuple[float, float]:
        a = math.radians(self.angle_deg)
        sx = math.sin(a) * (1.0 if self.direction == "right" else -1.0)
        return sx, math.cos(a)


@dataclass
class Echo:
    beam_path: float  # sound path to the reflector, mm (one way - EPOCH "beam path")
    amplitude: float  # % full screen height, before clipping
    label: str  # "backwall", "backwall_2", or defect id
    reflectors: list[str]
    bounces: int  # number of bottom-surface reflections
    x: float  # position of the reflection point, mm
    depth: float  # depth of the reflection point, mm
    time_us: float = 0.0


# --- geometry helpers ---------------------------------------------------------------------------
def _intersect(px, py, dx, dy, seg: Segment):
    """Ray (p + t d) vs segment. Returns t or None."""
    ex, ey = seg.x2 - seg.x1, seg.y2 - seg.y1
    denom = dx * ey - dy * ex
    if abs(denom) < 1e-12:
        return None
    wx, wy = seg.x1 - px, seg.y1 - py
    t = (wx * ey - wy * ex) / denom
    u = (wx * dy - wy * dx) / denom
    if t > 1e-7 and -1e-9 <= u <= 1 + 1e-9:
        return t
    return None


def _intersect_circle(px, py, dx, dy, c: Circle):
    """Returns (t, cos_factor) where cos_factor = sqrt(1-(offset/r)^2) or None."""
    ox, oy = px - c.cx, py - c.cy
    b = ox * dx + oy * dy
    disc = b * b - (ox * ox + oy * oy - c.r * c.r)
    if disc <= 0:
        return None
    t = -b - math.sqrt(disc)
    if t <= 1e-7:
        return None
    return t, math.sqrt(disc) / c.r


def _z_factor(seg: Segment, z: float) -> float:
    """1.0 inside the defect's z extent, tapering smoothly to 0 outside (finite defect length)."""
    if seg.z_range is None:
        return 1.0
    lo, hi = seg.z_range
    if lo <= z <= hi:
        return 1.0
    d = lo - z if z < lo else z - hi
    if d >= Y_TAPER_MM:
        return 0.0
    return 0.5 * (1.0 + math.cos(math.pi * d / Y_TAPER_MM))


def _gauss(angle_deg: float, sigma_deg: float) -> float:
    return math.exp(-0.5 * (angle_deg / sigma_deg) ** 2)


# --- the tracer ---------------------------------------------------------------------------------
def trace(segments: list, probe: Probe, max_beam_path: float):
    """
    Fire the ray fan and return (echoes, centre_ray_polyline).

    ``max_beam_path`` is the largest one-way sound path we care about (the screen range end).
    """
    edge = probe.beam_spread_deg
    sigma = max(edge / 2.35, 0.05)  # gaussian whose edge sits at ~ -24 dB
    ax, ay = probe.axis()
    base = math.atan2(ax, ay)  # angle of the axis from vertical, signed
    max_len = 2.0 * max_beam_path
    aperture = probe.diameter_mm * 0.5

    offsets = [(-edge + 2.0 * edge * i / (N_RAYS - 1)) for i in range(N_RAYS)]
    tx_w = [_gauss(o, sigma) for o in offsets]
    tx_sum = sum(tx_w)
    tx_w = [w / tx_sum for w in tx_w]

    rx_axis_angle = math.atan2(-ax, -ay)  # reverse of the transmit axis
    raw: dict[tuple, Echo] = {}
    centre_path: list[tuple[float, float]] = []

    for i, off in enumerate(offsets):
        a = base + math.radians(off)
        dx, dy = math.sin(a), math.cos(a)
        px, py = probe.x, 0.0
        length = 0.0
        amp = tx_w[i]
        hit_ids: list[str] = []
        bottom_bounces = 0
        bounces = 0
        first_pt = None  # where the ray first hit something other than the scanning surface
        poly = [(px, py)] if i == N_RAYS // 2 else None

        while bounces <= MAX_BOUNCES and length < max_len and amp > 1e-6:
            best_t, best_seg, best_cos = None, None, 1.0
            for seg in segments:
                if seg.z_range is not None and _z_factor(seg, probe.z) == 0.0:
                    continue
                if isinstance(seg, Circle):
                    hit = _intersect_circle(px, py, dx, dy, seg)
                    t, cosf = hit if hit else (None, 1.0)
                else:
                    t, cosf = _intersect(px, py, dx, dy, seg), 1.0
                if t is not None and (best_t is None or t < best_t):
                    best_t, best_seg, best_cos = t, seg, cosf
            if best_seg is None:
                break
            length += best_t
            px, py = px + dx * best_t, py + dy * best_t
            if poly is not None:
                poly.append((px, py))
            if length > max_len:
                break

            seg = best_seg
            amp *= seg.reflectivity * _z_factor(seg, probe.z)
            in_dx, in_dy = dx, dy  # direction the wave arrived with, before reflecting
            if isinstance(seg, Circle):
                # back-scatter, scaled so total echo ~ sqrt(r / 2s) of a flat reflector (cylinder far-field)
                s_one = max(length, seg.r)
                beam_w = max(2.0 * s_one * math.tan(math.radians(edge)) * 0.6, 1e-6)
                cover = min(1.0, 2.0 * seg.r / beam_w)
                amp *= best_cos * math.sqrt(min(1.0, seg.r / (2.0 * s_one))) / cover
                dx, dy = -dx, -dy
            else:
                dot = dx * seg.nx + dy * seg.ny
                dx, dy = dx - 2.0 * dot * seg.nx, dy - 2.0 * dot * seg.ny
            bounces += 1
            if seg.defect_id is not None:
                if not hit_ids or hit_ids[-1] != seg.defect_id:
                    hit_ids.append(seg.defect_id)
            elif seg.kind == "bottom":
                bottom_bounces += 1
            if first_pt is None and seg.kind != "top":
                first_pt = (px, py)

            # Arrived back at the scanning surface underneath the probe?  Then the probe "hears" it,
            # weighted by how well the arrival direction matches the probe's own beam axis.
            if seg.kind == "top" and in_dy < 0 and abs(px - probe.x) <= aperture:
                arrival = math.atan2(in_dx, in_dy)
                delta = math.degrees(_wrap(arrival - rx_axis_angle))
                rx_w = _gauss(delta, sigma)
                if rx_w > 1e-4:
                    _record(raw, hit_ids, bottom_bounces, length, amp * rx_w, first_pt or (px, py), probe)

        if poly is not None:
            centre_path = poly

    echoes = _merge(_finalise(raw, probe), probe)
    echoes = [e for e in echoes if e.amplitude >= MIN_ECHO_PERCENT]
    echoes = [e for e in echoes if e.beam_path <= max_beam_path * 1.0001]
    echoes.sort(key=lambda e: e.beam_path)
    return echoes, centre_path


def _merge(echoes: list[Echo], probe: Probe) -> list[Echo]:
    """Merge echoes with the same route that landed in neighbouring bins (bin edges are arbitrary)."""
    resolution = max(probe.wavelength * 1.5, 0.5)  # one-way mm
    out: list[Echo] = []
    for e in sorted(echoes, key=lambda e: e.beam_path):
        target = None
        for o in reversed(out):
            if e.beam_path - o.beam_path > resolution:
                break
            if o.reflectors == e.reflectors and o.bounces == e.bounces:
                target = o
                break
        if target is None:
            out.append(e)
            continue
        o, tot = target, target.amplitude + e.amplitude
        for f in ("beam_path", "x", "depth", "time_us"):
            setattr(o, f, (getattr(o, f) * o.amplitude + getattr(e, f) * e.amplitude) / tot)
        o.amplitude = tot
    return out


def _wrap(a: float) -> float:
    while a > math.pi:
        a -= 2 * math.pi
    while a < -math.pi:
        a += 2 * math.pi
    return a


def _record(raw, hit_ids, bottom_bounces, length, weight, pt, probe: Probe):
    """Merge rays that took the same route and arrive within one pulse length of each other."""
    resolution = max(probe.wavelength * 1.5, 0.5)
    key = (tuple(hit_ids), bottom_bounces, int(round(length / resolution)))
    e = raw.get(key)
    if e is None:
        e = Echo(0.0, 0.0, "", list(hit_ids), bottom_bounces, 0.0, 0.0)
        raw[key] = e
        e._acc = [0.0, 0.0, 0.0, 0.0]  # type: ignore[attr-defined]  # weighted sums: L, x, depth, weight
    acc = e._acc  # type: ignore[attr-defined]
    acc[0] += length * weight
    acc[1] += pt[0] * weight
    acc[2] += pt[1] * weight
    acc[3] += weight


def _finalise(raw: dict, probe: Probe) -> list[Echo]:
    out: list[Echo] = []
    v_mm_us = probe.velocity / 1000.0
    nf = probe.near_field
    for e in raw.values():
        sl, sx, sd, sw = e._acc  # type: ignore[attr-defined]
        if sw <= 0:
            continue
        length = sl / sw
        beam_path = length / 2.0
        spreading = 1.0 / (1.0 + beam_path / max(nf, 1e-6))
        atten = math.exp(-ATTENUATION_NP_PER_MM * length)
        e.beam_path = beam_path
        e.amplitude = 100.0 * AMPLITUDE_K * sw * spreading * atten
        e.x = sx / sw
        e.depth = sd / sw
        e.time_us = length / v_mm_us
        if e.reflectors:
            e.label = e.reflectors[0] if len(e.reflectors) == 1 else "+".join(e.reflectors)
        else:
            n = max(e.bounces, 1)
            e.label = "backwall" if n == 1 else f"backwall_{n}"
        out.append(e)
    return out


# --- A-scan rendering (VB: UT_display) ------------------------------------------------------------
def render_ascan(
    echoes: list[Echo],
    probe: Probe,
    *,
    range_mm: float,
    delay_mm: float = 0.0,
    gain_db: float = 0.0,
    points: int = 512,
    initial_pulse: bool = True,
    noise_percent: float = 0.0,
    noise_seed: int | None = None,
) -> dict:
    """
    Build the rectified A-scan trace. X axis is sound path in mm (one way) from ``delay_mm``
    to ``delay_mm + range_mm``; Y is % full screen height (clipped at 100).
    """
    gain = 10.0 ** (gain_db / 20.0)
    dx = range_mm / (points - 1)
    xs = [delay_mm + i * dx for i in range(points)]
    ys = [0.0] * points

    # pulse width in mm of beam path: ~1.5 wavelengths, but never thinner than ~2 display pixels
    sigma = max(probe.wavelength * 0.6, 1.2 * dx)

    pulses = [(e.beam_path, e.amplitude * gain) for e in echoes]
    if initial_pulse:
        # main bang + ring-down at the left edge of the screen (VB: initial_pulse -> amp = 400 / Y)
        pulses += [(0.0, 130.0), (1.6, 55.0), (3.2, 22.0), (4.8, 9.0)]
    for bp, amp in pulses:
        lo = max(0, int((bp - 5 * sigma - delay_mm) / dx))
        hi = min(points - 1, int((bp + 5 * sigma - delay_mm) / dx) + 1)
        for i in range(lo, hi + 1):
            ys[i] += amp * math.exp(-0.5 * ((xs[i] - bp) / sigma) ** 2)

    if noise_percent > 0:
        rng = random.Random(noise_seed)
        ys = [y + abs(rng.gauss(0.0, noise_percent / 2.0)) for y in ys]

    ys = [round(min(y, 100.0), 2) for y in ys]
    return {"x": [round(x, 3) for x in xs], "amplitude": ys}

import time

from drf_spectacular.utils import OpenApiExample, OpenApiParameter, extend_schema, extend_schema_view
from rest_framework.response import Response
from rest_framework.views import APIView

from . import scenarios
from .engine import Probe, render_ascan, trace
from .serializers import (
    AScanRequestSerializer,
    AScanResponseSerializer,
    ScenarioDetailSerializer,
    ScenarioListSerializer,
)


def _scenario_or_404(scenario_id):
    from rest_framework.exceptions import NotFound

    sc = scenarios.get(scenario_id)
    if sc is None:
        raise NotFound(f"Unknown scenario '{scenario_id}'. Valid ids: {', '.join(scenarios.SCENARIOS)}")
    return sc


SCENARIO_ID = OpenApiParameter(
    "scenario_id",
    str,
    OpenApiParameter.PATH,
    enum=list(scenarios.SCENARIOS),
    description="\n".join(f"* `{s.id}` - {s.name}" for s in scenarios.SCENARIOS.values()),
)


class ScenarioListView(APIView):
    @extend_schema(
        tags=["1. Scenarios"],
        operation_id="scenarios_list",
        summary="Step 1 - list the scenarios the user can pick from",
        description="Call once to fill the scenario picker. Use the `id` of the chosen scenario in every other URL.",
        responses={200: ScenarioListSerializer},
    )
    def get(self, request):
        return Response({"scenarios": [s.summary() for s in scenarios.SCENARIOS.values()]})


class ScenarioDetailView(APIView):
    @extend_schema(
        tags=["1. Scenarios"],
        operation_id="scenario_detail",
        summary="Step 2 - load the chosen scenario (draw the cross-section once)",
        description=(
            "Returns everything needed to draw the test piece **once**: the outline polygon, the weld zone, the defects, "
            "the area the probe may be dragged over (`probe_limits`) and the default probe/screen settings.\n\n"
            "Coordinates: `x` along the piece, `depth` down from the scanning surface (draw depth downwards!), `z` along the weld. "
            "The cross-section you draw is the x/depth plane; `z` is the second dimension of probe movement "
            "(e.g. a second slider, or a plan view).\n\n"
            "Pass `hide_defects=true` for an exam / blind-test mode - the defect list is omitted but the A-scan still shows them."
        ),
        parameters=[SCENARIO_ID, OpenApiParameter("hide_defects", bool, description="Omit the defect list (exam mode).")],
        responses={200: ScenarioDetailSerializer, 404: None},
    )
    def get(self, request, scenario_id):
        sc = _scenario_or_404(scenario_id)
        hide = request.query_params.get("hide_defects", "").lower() in ("1", "true", "yes")
        return Response(sc.detail(hide_defects=hide))


GUIDE = """
**Call this endpoint every time the probe moves.** It is stateless: send the full probe position and settings on every call and
redraw the A-scan from the response. A call takes roughly 5-30 ms.

### How to wire it to a drag
1. Load the scenario once (`GET /scenarios/{id}/`) and draw `outline`, `weld_zone` and the probe.
2. On drag, convert the pointer to `x` (mm along the piece) and, if you have a second axis, `z`.
3. Call `/ascan/?x=..&z=..` - **throttle to ~30 Hz** and ignore any response older than the latest request.
4. Plot `ascan.x` against `ascan.amplitude` (a line chart, X axis 0-100 etc. = `delay_mm .. delay_mm+range_mm`).
5. Draw `beam.centre_ray` on the cross-section to show where the sound goes. Use `echoes[]` for the readouts
   (depth, surface distance, amplitude) and for labels on the peaks.

### What the user should see
* **0 degree probe** - backwall echo at the plate thickness, followed by multiples at 2x, 3x ...
* **Angle probe (45/60/70)** - nothing until the beam meets a reflector; a defect gives one echo whose `beam_path_mm` grows with depth and distance.
* **Defects are finite**: they fade in/out as `z` moves across their `z_range`.
* Parameters you omit fall back to the scenario's `default_probe` / `default_screen`.

### Gotchas
* `x`/`z` outside the piece are **clamped**; `probe.clamped` tells you so you can stop the drag handle.
* `amplitude` is clipped at 100 - if `echoes[].saturated` is true, lower `gain_db`.
* `angle=0` is a compression (straight) beam; any other angle is a shear beam; `direction` only matters for angle beams.
* `range_mm` is the screen width in **sound path** (mm), not depth. For an angle beam, depth = path x cos(angle).
* Errors: `400` = invalid parameter (body lists the field), `404` = unknown `scenario_id`.
"""

EXAMPLES = [
    OpenApiExample(
        "Straight beam on the step wedge (thick end)",
        description="`GET /api/scenarios/step-wedge/ascan/?x=10&diameter_mm=6` - backwall echo at 25 mm. Move to x=110 and it moves to 12.5 mm.",
        value={"x": 10, "diameter_mm": 6},
        request_only=True,
    ),
    OpenApiExample(
        "60 degree probe finding lack of fusion",
        description="`GET /api/scenarios/weld-single-v/ascan/?x=140&z=70&angle=60&direction=left&frequency_mhz=4&gain_db=14`. Drag z to 160 and the echo disappears (defect ends at z=100).",
        value={"x": 140, "z": 70, "angle": 60, "direction": "left", "frequency_mhz": 4, "gain_db": 14},
        request_only=True,
    ),
]


class AScanView(APIView):
    """
    Call this every time the probe moves (GET with query params, or POST with a JSON body).
    A request takes ~5-30 ms, so it can be called on every mouse-move/throttled drag.
    """

    @extend_schema(
        tags=["2. Probe & A-scan"],
        operation_id="ascan_get",
        summary="Step 3 - move the probe, get the A-scan (GET)",
        description=GUIDE,
        parameters=[SCENARIO_ID, AScanRequestSerializer],
        examples=EXAMPLES,
        responses={200: AScanResponseSerializer, 400: None, 404: None},
    )
    def get(self, request, scenario_id):
        return self._run(scenario_id, request.query_params)

    @extend_schema(
        tags=["2. Probe & A-scan"],
        operation_id="ascan_post",
        summary="Step 3 - move the probe, get the A-scan (POST, same as GET)",
        description="Identical to the GET version, but parameters are sent as a JSON body. Use whichever your HTTP client prefers.",
        parameters=[SCENARIO_ID],
        request=AScanRequestSerializer,
        examples=[OpenApiExample("Angle probe on the weld", value={"x": 140, "z": 70, "angle": 60, "direction": "left", "frequency_mhz": 4, "gain_db": 14}, request_only=True)],
        responses={200: AScanResponseSerializer, 400: None, 404: None},
    )
    def post(self, request, scenario_id):
        return self._run(scenario_id, request.data)

    def _run(self, scenario_id, data):
        sc = _scenario_or_404(scenario_id)
        ser = AScanRequestSerializer(data=data)
        ser.is_valid(raise_exception=True)
        v = ser.validated_data

        dp, ds = sc.default_probe, sc.default_screen
        want_x, want_z = v.get("x", dp.get("x", sc.width / 2)), v.get("z", dp.get("z", sc.length / 2))
        x = min(max(want_x, 0.0), sc.width)
        z = min(max(want_z, 0.0), sc.length)
        probe = Probe(
            x=x,
            z=z,
            angle_deg=v.get("angle", dp.get("angle", 0.0)),
            direction=v.get("direction", dp.get("direction", "right")),
            frequency_mhz=v.get("frequency_mhz", dp.get("frequency_mhz", 5.0)),
            diameter_mm=v.get("diameter_mm", dp.get("diameter_mm", 10.0)),
        )
        range_mm = v.get("range_mm", ds.get("range_mm", 100.0))
        delay_mm = v.get("delay_mm", ds.get("delay_mm", 0.0))
        gain_db = v.get("gain_db", ds.get("gain_db", 0.0))

        t0 = time.perf_counter()
        echoes, centre = trace(sc.segments(), probe, delay_mm + range_mm)
        ascan = render_ascan(
            echoes,
            probe,
            range_mm=range_mm,
            delay_mm=delay_mm,
            gain_db=gain_db,
            points=v["points"],
            initial_pulse=v["initial_pulse"],
            noise_percent=v["noise_percent"],
            noise_seed=hash((round(x, 1), round(z, 1), probe.angle_deg)),
        )
        gain = 10.0 ** (gain_db / 20.0)

        echo_out = []
        for e in echoes:
            amp = e.amplitude * gain
            echo_out.append(
                {
                    "label": e.label,
                    "reflectors": e.reflectors,
                    "beam_path_mm": round(e.beam_path, 2),
                    "time_us": round(e.time_us, 2),
                    "amplitude_percent": round(min(amp, 100.0), 1),
                    "saturated": amp > 100.0,
                    "depth_mm": round(e.depth, 2),
                    "x_mm": round(e.x, 2),
                    "surface_distance_mm": round(e.x - probe.x, 2),
                    "on_screen": delay_mm <= e.beam_path <= delay_mm + range_mm,
                }
            )

        ascan.update({"x_unit": "mm sound path", "y_unit": "% full screen height", "range_mm": range_mm, "delay_mm": delay_mm, "gain_db": gain_db})
        return Response(
            {
                "scenario": sc.id,
                "probe": {
                    "x": round(probe.x, 3),
                    "z": round(probe.z, 3),
                    "clamped": (x != want_x) or (z != want_z),
                    "angle": probe.angle_deg,
                    "direction": probe.direction,
                    "frequency_mhz": probe.frequency_mhz,
                    "diameter_mm": probe.diameter_mm,
                    "wave_mode": probe.mode,
                    "velocity_m_s": probe.velocity,
                    "wavelength_mm": round(probe.wavelength, 3),
                    "beam_spread_deg": round(probe.beam_spread_deg, 2),
                    "near_field_mm": round(probe.near_field, 2),
                },
                "ascan": ascan,
                "echoes": echo_out,
                "beam": {"centre_ray": [[round(a, 2), round(b, 2)] for a, b in centre]},
                "compute_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        )

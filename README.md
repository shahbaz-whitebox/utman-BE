# UTman Probe / A-scan API

Django REST API built from the VB6 UTman simulator. The user picks a **scenario**, drags a **probe**,
and each position returns the **A-scan** (plus echo list and beam path) to redraw.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python manage.py runserver      # http://localhost:8000/api/docs/  (Swagger UI)
.venv/bin/python manage.py test
```

## Endpoints

| Method | URL | Purpose |
|---|---|---|
| GET | `/api/scenarios/` | list scenarios |
| GET | `/api/scenarios/{id}/` | geometry to draw (outline, weld zone, defects), probe limits, defaults. `?hide_defects=1` = exam mode |
| GET / POST | `/api/scenarios/{id}/ascan/` | **call on every probe move** (~5-30 ms) |

Scenarios: `plate-backwall`, `plate-lamination`, `step-wedge`, `sdh-block`, `weld-single-v`.

### `/ascan/` parameters (all optional, scenario defaults apply)
`x`, `z` (probe position, mm, clamped to the piece; `probe.clamped` tells you), `angle` (0 = straight beam,
else refracted shear angle), `direction` (`left`/`right`), `frequency_mhz`, `diameter_mm`,
`range_mm`, `delay_mm`, `gain_db`, `points`, `noise_percent`, `initial_pulse`.

### Response
```jsonc
{ "probe":  { "x":140, "z":70, "clamped":false, "wave_mode":"shear", "beam_spread_deg":4.96, "near_field_mm":31.25 },
  "ascan":  { "x":[0, 0.2], "amplitude":[100, 99],       // sound path mm -> X ; % full screen height -> Y
              "range_mm":100, "delay_mm":0, "gain_db":14 },
  "echoes": [ { "label":"lof_left", "beam_path_mm":27.7, "amplitude_percent":74.5, "depth_mm":13.8,
                "surface_distance_mm":-25.1, "x_mm":114.9, "time_us":17.3, "on_screen":true } ],
  "beam":   { "centre_ray": [[140,0],[105.4,20],[70.7,0]] },   // polyline to draw the beam on the cross-section
  "compute_ms": 4.4 }
```

### Frontend pattern
```js
const detail = await (await fetch(`${API}/scenarios/weld-single-v/`)).json();   // draw outline/defects once
async function onProbeDrag(x, z) {                                              // throttle ~30 Hz, drop stale responses
  const r = await (await fetch(`${API}/scenarios/weld-single-v/ascan/?x=${x}&z=${z}&angle=60&direction=left`)).json();
  chart.setData(r.ascan.x, r.ascan.amplitude); drawBeam(r.beam.centre_ray);
}
```
The API is stateless: send the full probe state each call.

## How it maps to the VB6 code
| VB6 | Here |
|---|---|
| `find_defect` ray fan, `Run_Leg` reflections | `engine.trace` |
| `ut(n).bp / .amp` echo list, `sort_beam` | `Echo`, `_merge` |
| `UT_display` | `engine.render_ascan` |
| `Cal_Halfangle_and_nearfield` (k=1.08), `Constant_velocity_*` | `Probe.beam_spread_deg / near_field`, 3200 / 5800 m/s |
| `draw_stepwedge`, weld preps, hidden defects | `scenarios.py` |

## Simplifications (vs. the VB app)
No mode conversion, no wedge delay / zero offset, defects are opaque, no DAC/TCG, no pipe curvature.
Amplitude is a calibrated model (25 mm backwall ~80 % at 0 dB, 5 MHz / 10 mm), not metrology grade.

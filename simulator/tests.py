from django.test import SimpleTestCase
from rest_framework.test import APIClient


class AScanApiTests(SimpleTestCase):
    def setUp(self):
        self.c = APIClient()

    def ascan(self, sid, **params):
        r = self.c.get(f"/api/scenarios/{sid}/ascan/", params)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def test_list_and_detail(self):
        r = self.c.get("/api/scenarios/").json()
        ids = {s["id"] for s in r["scenarios"]}
        self.assertIn("weld-single-v", ids)
        d = self.c.get("/api/scenarios/weld-single-v/").json()
        self.assertTrue(d["defects"])
        self.assertEqual(self.c.get("/api/scenarios/weld-single-v/?hide_defects=1").json()["defects"], [])
        self.assertEqual(self.c.get("/api/scenarios/nope/").status_code, 404)

    def test_backwall_at_thickness(self):
        d = self.ascan("plate-backwall", x=100, angle=0)
        bw = d["echoes"][0]
        self.assertEqual(bw["label"], "backwall")
        self.assertAlmostEqual(bw["beam_path_mm"], 25.0, delta=0.2)
        self.assertEqual(len(d["ascan"]["x"]), len(d["ascan"]["amplitude"]))
        # peak of the trace sits at the backwall
        i = max(range(100, 512), key=lambda k: d["ascan"]["amplitude"][k])
        self.assertAlmostEqual(d["ascan"]["x"][i], 25.0, delta=0.5)

    def test_moving_probe_changes_ascan(self):
        thick = self.ascan("step-wedge", x=10, diameter_mm=6)["echoes"][0]["beam_path_mm"]
        thin = self.ascan("step-wedge", x=110, diameter_mm=6)["echoes"][0]["beam_path_mm"]
        self.assertAlmostEqual(thick, 25.0, delta=0.3)
        self.assertAlmostEqual(thin, 12.5, delta=0.3)

    def test_lamination_only_seen_over_it(self):
        over = self.ascan("plate-lamination", x=100)["echoes"]
        off = self.ascan("plate-lamination", x=20)["echoes"]
        self.assertTrue(any(e["label"] == "lamination" and abs(e["beam_path_mm"] - 10) < 0.3 for e in over))
        self.assertFalse(any(e["label"] == "lamination" for e in off))

    def test_finite_defect_length_along_z(self):
        kw = dict(x=140, angle=60, direction="left", frequency_mhz=4, gain_db=14)
        inside = [e for e in self.ascan("weld-single-v", z=70, **kw)["echoes"] if e["label"] == "lof_left"]
        outside = [e for e in self.ascan("weld-single-v", z=160, **kw)["echoes"] if e["label"] == "lof_left"]
        self.assertTrue(inside)
        self.assertFalse(outside)

    def test_clamping_and_validation(self):
        d = self.ascan("plate-backwall", x=9999)
        self.assertTrue(d["probe"]["clamped"])
        self.assertEqual(d["probe"]["x"], 200)
        self.assertEqual(self.c.get("/api/scenarios/plate-backwall/ascan/", {"angle": 120}).status_code, 400)

    def test_post_matches_get(self):
        g = self.ascan("plate-backwall", x=60, z=30)
        r = self.c.post("/api/scenarios/plate-backwall/ascan/", {"x": 60, "z": 30}, format="json").json()
        self.assertEqual(g["ascan"]["amplitude"], r["ascan"]["amplitude"])

    def test_deterministic_with_noise(self):
        a = self.ascan("plate-backwall", x=50, noise_percent=3)["ascan"]["amplitude"]
        b = self.ascan("plate-backwall", x=50, noise_percent=3)["ascan"]["amplitude"]
        self.assertEqual(a, b)

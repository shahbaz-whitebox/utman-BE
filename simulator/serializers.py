from rest_framework import serializers


class AScanRequestSerializer(serializers.Serializer):
    """Everything is optional: omitted fields fall back to the scenario's defaults."""

    # probe position - this is what the frontend changes while the user drags the probe
    x = serializers.FloatField(required=False, help_text="Probe index point along the piece, mm. Clamped to the piece.")
    z = serializers.FloatField(required=False, help_text="Probe position along the scan/weld axis, mm. Clamped.")
    # probe type
    angle = serializers.FloatField(required=False, min_value=0, max_value=80, help_text="Refracted angle, degrees. 0 = straight beam.")
    direction = serializers.ChoiceField(required=False, choices=["right", "left"], help_text="Which way an angle beam points along x.")
    frequency_mhz = serializers.FloatField(required=False, min_value=0.5, max_value=25)
    diameter_mm = serializers.FloatField(required=False, min_value=3, max_value=30)
    # screen settings
    range_mm = serializers.FloatField(required=False, min_value=5, max_value=2000, help_text="Screen width in sound path (mm).")
    delay_mm = serializers.FloatField(required=False, min_value=0, max_value=2000, help_text="Sound path at the left edge of the screen.")
    gain_db = serializers.FloatField(required=False, min_value=-30, max_value=80)
    points = serializers.IntegerField(required=False, min_value=64, max_value=4096, default=512)
    noise_percent = serializers.FloatField(required=False, min_value=0, max_value=20, default=0, help_text="Electronic noise floor (deterministic per position).")
    initial_pulse = serializers.BooleanField(required=False, default=True)


# --------------------------------------------------------------------------------------------------
# Response serializers - these exist purely so Swagger documents every field the API returns.
# --------------------------------------------------------------------------------------------------
class ScenarioSummarySerializer(serializers.Serializer):
    id = serializers.CharField(help_text="Use this in the URL, e.g. `weld-single-v`.")
    name = serializers.CharField()
    description = serializers.CharField(help_text="What the scenario teaches / where the defects are hiding.")
    thickness_mm = serializers.FloatField()
    width_mm = serializers.FloatField(help_text="Length of the piece along x. Valid probe x range is 0..width_mm.")
    length_mm = serializers.FloatField(help_text="Extent along the scan/weld axis z. Valid probe z range is 0..length_mm.")
    defect_count = serializers.IntegerField()


class ScenarioListSerializer(serializers.Serializer):
    scenarios = ScenarioSummarySerializer(many=True)


class DefectSerializer(serializers.Serializer):
    id = serializers.CharField(help_text="Matches `echoes[].label` / `echoes[].reflectors` in the A-scan response.")
    name = serializers.CharField()
    kind = serializers.ChoiceField(choices=["planar", "circle"])
    geometry = serializers.DictField(
        help_text="planar: `{x1,y1,x2,y2}` (a line in the x/depth plane).  circle: `{cx,cy,r}`. All mm; y is depth."
    )
    z_range = serializers.ListField(
        child=serializers.FloatField(), allow_null=True, help_text="[z_start, z_end] - the defect only exists between these z values. null = full length."
    )
    description = serializers.CharField()


class ScenarioDetailSerializer(ScenarioSummarySerializer):
    outline = serializers.ListField(
        child=serializers.ListField(child=serializers.FloatField()),
        help_text="Closed polygon `[[x,depth],...]` of the cross-section. First edge is the scanning surface (depth 0). Draw with depth increasing DOWN.",
    )
    weld_zone = serializers.ListField(
        child=serializers.ListField(child=serializers.FloatField()), allow_null=True, help_text="Weld polygon to shade, or null."
    )
    probe_limits = serializers.DictField(help_text="`{x:[min,max], z:[min,max]}` - the range the probe may be dragged over.")
    default_probe = serializers.DictField(help_text="Suggested starting probe settings; they are also the defaults of `/ascan/`.")
    default_screen = serializers.DictField(help_text="Suggested range_mm / delay_mm / gain_db; also the defaults of `/ascan/`.")
    defects_hidden = serializers.BooleanField()
    defects = DefectSerializer(many=True)
    coordinate_system = serializers.CharField()


class ProbeStateSerializer(serializers.Serializer):
    x = serializers.FloatField(help_text="Probe x actually used (after clamping).")
    z = serializers.FloatField(help_text="Probe z actually used (after clamping).")
    clamped = serializers.BooleanField(help_text="true if the requested x/z was outside the piece and was pulled back to the edge.")
    angle = serializers.FloatField()
    direction = serializers.CharField()
    frequency_mhz = serializers.FloatField()
    diameter_mm = serializers.FloatField()
    wave_mode = serializers.ChoiceField(choices=["compression", "shear"], help_text="angle 0 => compression, otherwise shear.")
    velocity_m_s = serializers.FloatField(help_text="3200 m/s shear, 5800 m/s compression (from the VB6 constants).")
    wavelength_mm = serializers.FloatField()
    beam_spread_deg = serializers.FloatField(help_text="Half-angle of the beam fan (VB6 `BS_angle`, k = 1.08).")
    near_field_mm = serializers.FloatField(help_text="Near-field length D^2 / 4 lambda (VB6 `NearField`).")


class AScanTraceSerializer(serializers.Serializer):
    x = serializers.ListField(child=serializers.FloatField(), help_text="Horizontal axis: sound path in mm, from delay_mm to delay_mm+range_mm. Length = `points`.")
    amplitude = serializers.ListField(child=serializers.FloatField(), help_text="Vertical axis: % full screen height, 0-100 (clipped). Same length as x.")
    x_unit = serializers.CharField()
    y_unit = serializers.CharField()
    range_mm = serializers.FloatField()
    delay_mm = serializers.FloatField()
    gain_db = serializers.FloatField()


class EchoSerializer(serializers.Serializer):
    label = serializers.CharField(help_text="`backwall`, `backwall_2` (2nd multiple) ... or the defect id that caused it.")
    reflectors = serializers.ListField(child=serializers.CharField(), help_text="Defect ids the sound touched on its way (empty = backwall only).")
    beam_path_mm = serializers.FloatField(help_text="One-way sound path to the reflector - the echo's position on the A-scan X axis.")
    time_us = serializers.FloatField(help_text="Round-trip time of flight in microseconds.")
    amplitude_percent = serializers.FloatField(help_text="Echo height in % full screen height, with gain applied, capped at 100.")
    saturated = serializers.BooleanField(help_text="true if the echo would exceed 100 % (lower the gain).")
    depth_mm = serializers.FloatField(help_text="Depth of the reflection point below the scanning surface.")
    x_mm = serializers.FloatField(help_text="x position of the reflection point.")
    surface_distance_mm = serializers.FloatField(help_text="Signed horizontal distance from the probe to the reflection point (negative = towards smaller x).")
    on_screen = serializers.BooleanField(help_text="false if the echo lies outside delay..delay+range.")


class BeamSerializer(serializers.Serializer):
    centre_ray = serializers.ListField(
        child=serializers.ListField(child=serializers.FloatField()),
        help_text="`[[x,depth],...]` polyline of the beam's centre line including skips - draw it over the cross-section.",
    )


class AScanResponseSerializer(serializers.Serializer):
    scenario = serializers.CharField()
    probe = ProbeStateSerializer()
    ascan = AScanTraceSerializer()
    echoes = EchoSerializer(many=True)
    beam = BeamSerializer()
    compute_ms = serializers.FloatField()

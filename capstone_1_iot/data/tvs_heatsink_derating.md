# TVS Clamp & Heatsink Derating Specifications

## Inductive Ringing & TVS Clamp Limits
- Fit a bidirectional or unidirectional TVS diode across motor phase leads to clamp inductive switching spikes below 85.0 V.
- Never allow transient Vds ringing to exceed the IRF540N 100.0 V avalanche breakdown rating; trigger CRITICAL shutdown above 100.0 V.

## Heatsink & Thermal Derating
- Nominal IRF540N Rds(on) is 0.077 Ohm at 25 C and rises with junction temperature; compute conduction loss via P = Id^2 * Rds(on).
- Derate continuous drain current linearly when ambient enclosure temperature Ta exceeds 55.0 C so junction temperature Tj = Ta + P * RthetaJA stays below 85.0 C.
- Use a heatsink keeping effective thermal resistance RthetaJA <= 15.0 C/W for continuous loads above 5.0 A in sealed IP65 enclosures.

## Bus Brownout & Telemetry Integrity
- Flag a brownout warning when the 24 V industrial rail drops toward 18.0 V, and enforce CRITICAL fault below 18.0 V with recovery hysteresis at 20.0 V.
- Quarantine any telemetry row containing NaN, Inf, missing node_id, or non-numeric sensor fields rather than treating it as nominal.

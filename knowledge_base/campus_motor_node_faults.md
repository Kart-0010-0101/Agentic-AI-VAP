# Campus IoT Motor Node Fault & Quarantine Standard

- **Vds Inductive Spike Limit**: Clamp motor switching ringing below 85 V using TVS diodes; any Vds peak above 100 V is CRITICAL.
- **Thermal Limit**: Continuous sealed enclosure temperature must remain <= 85 C; compute junction temperature via Tj = Ta + (Id^2 * Rds(on)) * RthetaJA.
- **Bus Brownout Limit**: 24 V industrial rail must stay >= 18.0 V; readings below 18.0 V are CRITICAL and brownout warnings require inspection.
- **Quarantine Policy**: Telemetry rows containing NaN, Inf, missing node_id, or missing sensor values must be quarantined and never treated as NOMINAL.

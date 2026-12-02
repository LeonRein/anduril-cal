# anduril-cal

Brightness calibration for Anduril flashlights with a smartphone camera.

- `firmware/` – calibration firmware: my Anduril fork (`anduril/` submodule) plus a calibration
  mode that plays measurement sequences, with safety cut-offs and a host simulator.
- `app/` – measurement web app for Chrome on Android (GitHub Pages): fixed camera exposure,
  records the brightness of an image region per frame.
- `analysis/` – Python analysis: turns a recording into PWM curves, range and path ratios.
- `sequences/` – the measurement sequences, shared by firmware and analysis.

Status and plan: [docs/PLAN.md](docs/PLAN.md).

## Setup

```bash
git clone --recurse-submodules <this repo>
```

Firmware build needs `avr-gcc` and `avr-libc`; analysis uses `uv`.

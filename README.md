# moss

A local family assistant for a Raspberry Pi 5 (4 GB). It lowers the everyday mental load of a family:
reminders that ask for an acknowledgement, a morning briefing, and appointments over a messenger channel.

Status: early setup, no usable code yet.

## Principles

- Runs locally. The language model runs on a machine in the home network; code is the fallback.
- The model never writes on its own: every change is confirmed in code before it is stored.
- This repository holds code only. No real names, phone numbers, appointments or messages, ever.
  Tests and examples use synthetic data only.
- Changes reach `main` only through a pull request with green CI.

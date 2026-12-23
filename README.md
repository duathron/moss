# moss

A local family assistant for a Raspberry Pi 5 (4 GB). It lowers the everyday mental load of a family:
reminders that ask for an acknowledgement, a morning briefing, and appointments over a messenger channel.

Status: early setup, no usable code yet.

## Principles

- Runs locally. By default no language model is asked: moss understands messages with its own rules and opens no
  connection for that.
- With `--llm claude`: Claude over the API for messages the rules do not understand, behind a filter that runs on the
  device and replaces names before anything is sent. moss asks only if a measured run has released this model, these
  requests and the files that understand a message; otherwise it says so at the start and goes on with its own rules.
  Then check that `~/.config/moss/claude-release.json` is there, belongs to you with mode 0600 and was measured with
  these files, that no other file (such as `.DS_Store`) lies in `src/moss/wordlists/`, and that `--llm` is written out.
- The model never writes on its own: every change is confirmed in code before it is stored.
- This repository holds code only. No real names, phone numbers, appointments or messages, ever.
  Tests and examples use synthetic data only.
- Changes reach `main` only through a pull request with green CI.

## Container check

CI runs the container check in its own job `container`, with `main`'s copy of the check against the pull request.
To run it on your machine, you need Docker and no moss project on the Docker daemon:

```sh
/bin/sh scripts/container_check.sh . scripts/container_policy.py
```

- It builds the image and creates the container, starts it once, and prints `container_check: OK` when every rule holds.
- It refuses to run (exit code 4) if a moss project, the volume `moss_moss-data`, the network `moss_default` or a
  `moss-check=ref` container already exists on the daemon. It deletes none of them.
- It overwrites a `moss:local` tag on your Docker host.
- It handles no secrets, and the build context excludes `.env*`, databases and key files.
- The live tests (`/bin/sh tests/live/run.sh`) follow the same rules and need the same empty daemon.

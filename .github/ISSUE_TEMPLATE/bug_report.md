---
name: Bug report
about: Something went wrong on your setup
labels: bug
---

**What you did, what you expected, what happened instead**


**Which part** (the install, the service, a hook at session start or on each message, the worker, the night run)


**Your setup**

- Distribution:
- `python3 --version`:
- `claude --version`:
- `ollama --version`:

**`bash scripts/install.sh --check`** (it changes nothing and spends one small model call; if the install
itself failed, its whole output instead)

```
```

**Anything odd in `journalctl --user -u memory-service`** (or `-u memory-worker`, `-u memory-night`)

```
```

Look every log over before you paste it: it can hold your project names, paths and lines from your
sessions. Never attach anything from the data root (the stores, the transcripts, `service.token`).

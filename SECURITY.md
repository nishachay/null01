# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| `0.1.x` | Yes |

## Reporting a Vulnerability

Please report security issues privately using GitHub **Security Advisories** on this repository rather than opening a public issue.

Include:
- Steps to reproduce or a minimal proof of concept.
- Affected component (companion app, localhost daemon, packaging, or firmware).
- Expected impact.

## Security Model Notes

- The local HTTP/SSE API binds only to `127.0.0.1:8765`, validates `Host` / `Origin` headers, rejects cross-site requests, and caps request bodies at `1 MiB`.
- Runtime locks and IPC flags live in `$XDG_RUNTIME_DIR/null01/` (`0700` per-user directory) instead of `/tmp`.
- Linux virtual input access uses a udev rule (`packaging/99-null01-uinput.rules`, `MODE="0660", GROUP="input", TAG+="uaccess"`), never `chmod 0666`.
- Voice API keys are stored locally in `~/.config/null01/voice.json` with `0600` permissions and are never returned by status endpoints or logged.

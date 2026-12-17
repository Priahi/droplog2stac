# Security

## Supported versions

Security fixes land on the latest release. `0.1.x` is the current series.

## Reporting a vulnerability

Open a private report:

https://github.com/Priahi/droplog2stac/security/advisories/new

Include the version, the input that triggers the issue, and what an attacker gains. Do not file a public issue for a vulnerability that is not yet fixed.

## What this package does

`droplog2stac` reads local log and photo files and writes a catalog directory. It does not phone home and it does not fetch links stored in a catalog. Treat logs, GPX, GeoJSON, SRT, and photo directories as untrusted input. Paths from those files are copied into STAC links. GPX is parsed with the Python standard library XML parser.

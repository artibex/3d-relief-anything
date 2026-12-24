# Security

## Report a vulnerability

Please report it privately, not in a public issue: on GitHub open the
[Security tab](https://github.com/artibex/3d-relief-anything/security) and choose
**Report a vulnerability** (private vulnerability reporting). Say which version or
image tag you use, what you did and what happened.

## Supported version

Only the latest release is supported. Update with `make update`.

## Security model

* The app has **no login of its own** and no user accounts.
* By default it listens on the loopback address only (`127.0.0.1`), so just the
  machine it runs on can use it.
* For any other access put a reverse proxy **with a login** in front of it, see
  [docs/reverse-proxy.md](docs/reverse-proxy.md). Never publish it to the open
  internet without one.
* Whoever can use the app can upload pictures and use processor time and memory.
  Whoever knows the random id of a job can fetch its files until they are
  deleted. A full data folder removes the oldest ones early (see `RELIEF_DATA_MAX_MB`).

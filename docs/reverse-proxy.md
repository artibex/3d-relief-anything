# Behind a reverse proxy with login

The app has no login of its own. On your own computer it listens on
`127.0.0.1` only. To publish it, put a reverse proxy with authentication (here:
Authelia) in front of it and do not publish port 8000 itself.

## Caddy and an existing Authelia

Ready files: [`examples/authelia/`](examples/authelia/). They expect a running
Authelia that Caddy reaches as `authelia:9091` on the Docker network
`authelia`. Set your host name in the `Caddyfile`, then:

```sh
docker compose -f docs/examples/authelia/docker-compose.yml up -d
```

What matters:

* `RELIEF_TRUSTED_PROXIES` names the network of the proxy. Only then are
  `X-Forwarded-For` (rate limit per real client) and `X-Forwarded-Host` used.
* The app sends its own security headers and a strict content security policy.
  TLS and `Strict-Transport-Security` belong to the proxy.
* The proxy's upload limit must be at least `RELIEF_MAX_UPLOAD_MB` + 1 MB.
* If browser requests are refused with `forbidden_origin`, the proxy removes
  `Sec-Fetch-Site` and rewrites `Host`: pass the `Host` header on, or list the
  public address in `RELIEF_ALLOWED_ORIGINS`.

## Under a sub path with nginx

All URLs of the page are relative. The address needs the trailing slash, so
redirect the short form:

```nginx
location = /relief { return 308 /relief/; }
location /relief/ {
    # your Authelia auth_request snippet goes here
    proxy_pass http://127.0.0.1:8000/;          # the trailing slash strips /relief
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    client_max_body_size 21m;
}
```

If the proxy does not strip the prefix (`proxy_pass` without the trailing
slash), set `RELIEF_ROOT_PATH=/relief`.

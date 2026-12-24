# Behind a reverse proxy with login

The app has no login of its own. On your own computer it listens on
`127.0.0.1` only. To publish it, put a reverse proxy with authentication (here:
Authelia) in front of it and do not publish port 8000 itself.

> ### ⚠️ Before you update an existing installation
> Set `RELIEF_ALLOWED_HOSTS` to your public host name **first**, then update. A
> proxy that passes the `Host` header on (Caddy, Traefik, the files here) is
> otherwise refused after the update, also with `RELIEF_TRUSTED_PROXIES` set. A
> browser then shows the page "This address is not allowed yet"; the API answers
> `421 unknown_host`. The health check stays green, so it does not show this.

**Careful without compose:** `docker run -p 8000:8000` listens on all
interfaces, so everybody in your network reaches the app without a login. Write
`docker run -p 127.0.0.1:8000:8000` instead.

## Caddy or nginx with an existing Authelia

Both examples expect a running Authelia that the proxy reaches as
`authelia:9091` on the Docker network `authelia`.

| Proxy | Files | To set up |
|---|---|---|
| Caddy | [`examples/authelia/`](examples/authelia/) | host name |
| nginx | [`examples/nginx-authelia/`](examples/nginx-authelia/) | host name, certificates |

Replace `relief.example.org` in the proxy file and in `docker-compose.yml`, then:

```sh
docker compose -f docs/examples/authelia/docker-compose.yml up -d
# or
docker compose -f docs/examples/nginx-authelia/docker-compose.yml up -d
```

nginx does not fetch certificates itself. Put `fullchain.pem` and `privkey.pem`
into `examples/nginx-authelia/certs/`, readable for user 101.

What matters:

* `RELIEF_ALLOWED_HOSTS` names the public host name. Requests under another name
  get `421 unknown_host` (protection against DNS rebinding).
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
redirect the short form. Take the login from the nginx example above: without
its `auth_request` lines the app is open to everybody.

```nginx
location = /relief { return 308 /relief/; }
location /relief/ {
    auth_request /internal/authelia/authz;
    auth_request_set $redirection_url $upstream_http_location;
    error_page 401 = @login;
    proxy_pass http://127.0.0.1:8000/;          # the trailing slash strips /relief
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    client_max_body_size 21m;
}
```

If the proxy does not strip the prefix (`proxy_pass` without the trailing
slash), set `RELIEF_ROOT_PATH=/relief`.

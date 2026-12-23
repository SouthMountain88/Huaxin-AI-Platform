"""Future V1.1 HTTP ingress. Not imported by the development or RC5 services."""

import re
from types import SimpleNamespace

HOSTS = ("192.168.10.100:8080", "192.168.9.3:8080", "221.12.123.74:8080")
ORIGINS = {host: "http://" + host for host in HOSTS}
CANONICAL = ORIGINS[HOSTS[0]]


def lan_settings():
    # Only the local reverse proxy can normalize an accepted origin to CANONICAL.
    return SimpleNamespace(
        frontend_origin=CANONICAL,
        api_base_url=CANONICAL + "/v1",
        allowed_public_hosts=HOSTS,
        public_origins=tuple(ORIGINS.values()),
        session_hours=168,
        cookie_secure=False,
        cookie_name="hx_v11_http",  # bind in both services at V1.1 launch
        idle_minutes=30,  # legacy short sessions only
    )


def ingress():
    """nginx http{} and server{} fragments for the future independent web instance.

    Use in place of the old single-host and proxy headers, before locations.
    Retain SSE options, cookie protection, other security headers and upload limits.
    """
    public = ['map "$host|$http_host" $hx_public {', '    default "";']
    sources = ['map "$http_host|$http_origin" $hx_origin {', '    default "invalid";']
    # On HTTP Chromium may omit both Origin and Fetch Metadata on same-origin GET.
    # Restrict the fallback to office reads with an explicit, exact matching Referer.
    reads = [
        'map "$request_method|$uri|$http_host|$http_origin|$http_sec_fetch_site|$http_referer" $hx_app_origin {',
        "    default $hx_origin;",
    ]
    for host, origin in ORIGINS.items():
        public.append(f'    "{host.split(":")[0]}|{host}" "{origin}";')
        sources.extend([f'    "{host}|" "";', f'    "{host}|{origin}" "{CANONICAL}";'])
        reads.append(
            r"    ~^GET\|/api/v1/playground/office/(?:jobs(?:/[0-9a-f-]+)?|files/[0-9a-f-]+/download)\|"
            + re.escape(host)
            + r"\|\|\|"
            + re.escape(origin)
            + f'/ "{CANONICAL}";'
        )
    maps = "\n".join([*public, "}", *sources, "}", *reads, "}"])
    names = " ".join(h.split(":")[0] for h in HOSTS)
    server = f"""listen {HOSTS[0]};
server_name {names};
if ($hx_public = "") {{ return 421; }}
if ($hx_origin = "invalid") {{ return 403; }}
allow 192.168.0.0/16;
allow 10.0.0.0/8;
allow 172.16.0.0/12;
deny all;
add_header Referrer-Policy same-origin always;
proxy_set_header Host 127.0.0.1;
proxy_set_header Origin $hx_app_origin;
proxy_set_header X-Forwarded-Proto http;
proxy_set_header X-Forwarded-For $remote_addr;
proxy_set_header X-Real-IP $remote_addr;
proxy_set_header X-Forwarded-Host "";
proxy_set_header Forwarded "";
proxy_set_header Authorization $http_authorization;
proxy_set_header Connection "";
proxy_set_header Accept-Encoding "";
proxy_http_version 1.1;
proxy_next_upstream off;
proxy_buffering off;
proxy_request_buffering off;
location = /api/v1/me/models {{
    proxy_pass http://127.0.0.1:18582;
    sub_filter_types application/json;
    sub_filter_once off;
    sub_filter '{CANONICAL}/v1' '$hx_public/v1';
}}"""
    return maps, server

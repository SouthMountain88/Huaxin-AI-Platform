from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from lan_http import ingress
maps, server = ingress()
print("""worker_processes 1;
pid /data/huaxin/nginx/v11.pid;
error_log stderr warn;
events { worker_connections 512; }
http {
include /etc/nginx/mime.types;
default_type application/octet-stream;
server_tokens off;
access_log off;
client_body_temp_path /data/huaxin/nginx/body;
proxy_temp_path /data/huaxin/nginx/proxy;
fastcgi_temp_path /data/huaxin/nginx/fcgi;
uwsgi_temp_path /data/huaxin/nginx/uwsgi;
scgi_temp_path /data/huaxin/nginx/scgi;
"""+maps+"""
server {
"""+server+"""
proxy_read_timeout 260s;
add_header X-Content-Type-Options nosniff always;
add_header X-Frame-Options DENY always;
add_header Cache-Control no-store always;
root /data/huaxin/current/ui;
client_max_body_size 6m;
location /internal { return 404; }
location /v1/ { proxy_pass http://127.0.0.1:18580; }
location /api/v1/playground/ { client_max_body_size 101m; proxy_pass http://127.0.0.1:18580; }
location ~ ^/api/v1/admin/models/[^/]+/probe$ { proxy_pass http://127.0.0.1:18580; }
location /api/ { proxy_pass http://127.0.0.1:18582; }
location / { try_files $uri $uri/ /index.html; }
}
}""")

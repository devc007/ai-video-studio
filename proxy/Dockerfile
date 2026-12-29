FROM nginxinc/nginx-unprivileged:stable-alpine
COPY --chmod=755 limits.sh /docker-entrypoint.d/40-limits.sh
COPY api_proxy.conf /etc/nginx/api_proxy.conf
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY html/ /usr/share/nginx/html/

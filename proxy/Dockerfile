FROM nginxinc/nginx-unprivileged:stable-alpine
# Security updates that are newer than the base image. The base image pins the Nginx version, so a
# normal upgrade skips Nginx without a message. It comes from its own signed repository.
# The four modules are not used here.
USER root
RUN apk del --no-network nginx-module-geoip nginx-module-image-filter nginx-module-njs nginx-module-xslt \
 && apk upgrade --no-cache \
 && apk add --no-cache -X "https://nginx.org/packages/alpine/v$(cut -d. -f1,2 /etc/alpine-release)/main" "nginx>=1.30.8"
COPY --chmod=755 limits.sh /docker-entrypoint.d/40-limits.sh
COPY api_proxy.conf /etc/nginx/api_proxy.conf
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY html/ /usr/share/nginx/html/
# Not root
USER 101

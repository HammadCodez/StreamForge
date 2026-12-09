# Gateway image: the web app is built here and served as static files (D11). Node exists
# only in the build stage; the running image is plain Nginx.

FROM node:24.22.3-alpine3.24 AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# Types are generated from the API's OpenAPI schema, then checked, linted and exported
RUN npm run typecheck && npm run lint && npm run build

FROM nginx:1.30.8-alpine
COPY infra/nginx/nginx.conf /etc/nginx/nginx.conf
COPY infra/nginx/proxy_api.conf /etc/nginx/proxy_api.conf
COPY infra/nginx/security_headers.conf /etc/nginx/security_headers.conf
COPY infra/nginx/templates /etc/nginx/templates
COPY --from=web /web/out /usr/share/nginx/html
# Non-root (CLAUDE §6.7): the image's nginx user; temp paths and rendered config are in /tmp
USER 101:101

# Monicomm web: builds the UI, then serves it with nginx (which also proxies /api to the api service).
FROM node:22.13.1-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# mock = Chat AI runs the in-browser demo; api = it asks the local model through POST /api/v1/chat
ARG VITE_CHAT_BACKEND=mock
ENV VITE_CHAT_BACKEND=$VITE_CHAT_BACKEND
RUN npm run build

FROM nginx:1.27.3-alpine
# a template: the image's entrypoint fills in MONICOMM_* variables (Grafana frames) at start
COPY nginx.conf /etc/nginx/templates/default.conf.template
ENV NGINX_ENVSUBST_FILTER=^MONICOMM_ \
    MONICOMM_GRAFANA_FRAME_SRC=""
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD wget -qO- http://127.0.0.1:8080/ >/dev/null || exit 1

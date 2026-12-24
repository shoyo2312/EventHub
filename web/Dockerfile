# syntax=docker/dockerfile:1
FROM node:26-slim AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts
COPY . .
RUN npm run build

FROM nginx:1.31@sha256:d7651a0bea498cc758e97b83fd83bfd43971169f4a5ef8009ccda1cec48813e7
# deploy.sh cleans up old images by this label, so it never touches another project's.
LABEL org.opencontainers.image.title=eventhub
ENV NGINX_ENVSUBST_OUTPUT_DIR=/tmp MEDIA_BASE_URL=https:
COPY templates /etc/nginx/templates
COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=build /web/dist /srv/web
USER nginx
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 CMD ["curl", "-fsS", "-o", "/dev/null", "http://127.0.0.1:8080/"]

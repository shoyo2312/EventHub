# syntax=docker/dockerfile:1
FROM node:26-slim AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts
COPY . .
RUN npm run build

FROM nginx:1.30@sha256:3365b0811db5367912f2591c660ec6b4ec3795f3a9e02f675104d1bd25bbb652
# deploy.sh cleans up old images by this label, so it never touches another project's.
LABEL org.opencontainers.image.title=eventhub
ENV NGINX_ENVSUBST_OUTPUT_DIR=/tmp MEDIA_BASE_URL=https:
COPY templates /etc/nginx/templates
COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=build /web/dist /srv/web
USER nginx
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 CMD ["curl", "-fsS", "-o", "/dev/null", "http://127.0.0.1:8080/"]

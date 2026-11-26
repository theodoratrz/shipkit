# syntax=docker/dockerfile:1

# ---- build: compile the React app to static files
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci --no-audit --no-fund; else npm install --no-audit --no-fund; fi
COPY . .
RUN npm run build

# ---- runtime: unprivileged nginx serves the files and proxies /api to the backend
FROM nginxinc/nginx-unprivileged:stable-alpine
ENV BACKEND_URL=http://backend:8000
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
# The base image already runs as uid 101; saying so explicitly keeps scanners (and readers) sure.
USER 101
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD ["wget", "-qO-", "http://127.0.0.1:8080/healthz"]

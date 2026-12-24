# One image, two uses: the hosted demo (default) and the guard on its own.
FROM node:22-alpine AS web
WORKDIR /src/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY docs/results /src/docs/results
COPY web ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
RUN useradd --create-home --uid 1000 app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY parchi parchi
COPY demo demo
COPY bench bench
COPY profile profile
COPY --from=web /src/web/dist web/dist
USER app
EXPOSE 7860 8080 8090
CMD ["sh", "-c", "exec uvicorn demo.bundle:app --host 0.0.0.0 --port ${PORT:-7860}"]

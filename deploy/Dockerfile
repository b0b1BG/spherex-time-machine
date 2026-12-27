# One image: Go server + Python pipeline worker + static web app.
# Build: docker build -f deploy/Dockerfile -t spherex-time-machine .
# Run:   docker run -p 8090:8090 -v stm-data:/app/data spherex-time-machine

FROM golang:1.23-bookworm AS gobuild
WORKDIR /src
COPY server/go.mod server/go.sum ./
RUN go mod download
COPY server/ ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /stm-server .

FROM python:3.13-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    STM_ROOT=/app STM_PYTHON=/usr/local/bin/python STM_ADDR=:8090
WORKDIR /app
COPY pipeline/requirements.txt pipeline/requirements.txt
RUN pip install --no-cache-dir -r pipeline/requirements.txt
COPY pipeline/ pipeline/
COPY web/ web/
COPY fields.json ./
COPY --from=gobuild /stm-server /usr/local/bin/stm-server
RUN useradd -m -u 10001 stm && mkdir -p /app/data && chown -R stm /app/data
USER stm
VOLUME ["/app/data"]
EXPOSE 8090
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8090/api/health').status==200 else 1)"
CMD ["stm-server"]

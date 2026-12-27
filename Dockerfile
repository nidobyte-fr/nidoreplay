FROM python:3.13-slim-trixie

ARG BUILD_VERSION
ARG BUILD_ARCH

LABEL \
    io.hass.version="${BUILD_VERSION}" \
    io.hass.type="app" \
    io.hass.arch="aarch64|amd64"

WORKDIR /opt/nidoreplay

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg tzdata && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY run.sh /run.sh
RUN chmod a+x /run.sh

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

EXPOSE 8099
VOLUME /data

HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
    CMD python3 -c "import socket; socket.create_connection(('127.0.0.1', 8099), 3).close()"

CMD [ "/run.sh" ]

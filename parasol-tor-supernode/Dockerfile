FROM thetorproject/snowflake-proxy:v2.15.4@sha256:7d442bc13392fd3f4ab67ff7c457773ccfc4996e25f14c67081b9375c690e367 AS snowflake_bin

FROM thetorproject/obfs4-bridge:0.26

USER root

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 ca-certificates procps \
    && rm -rf /var/lib/apt/lists/*

COPY --from=snowflake_bin /bin/proxy /usr/local/bin/snowflake-proxy

WORKDIR /app
COPY app/server.py /app/server.py
COPY app/index.html /app/index.html

EXPOSE 3800 9001 9002

ENTRYPOINT ["python3", "/app/server.py"]

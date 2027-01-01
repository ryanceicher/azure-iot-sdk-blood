# Ubuntu 24.04 Linux AMD64. Refresh this digest and retest both stages together.
ARG BASE=docker.io/library/ubuntu:24.04@sha256:2cdbdced2e493da98397988c0b9d4da21e8d4e4294a9bda51ee17d2df95e246a

FROM ${BASE} AS build
RUN test "$(dpkg --print-architecture)" = amd64 && apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      ca-certificates git python3 make build-essential binutils cmake clang-18 lld-18 \
      openssl libssl-dev libcurl4-openssl-dev uuid-dev && rm -rf /var/lib/apt/lists/*
ENV BLOOD_CC=/usr/lib/llvm-18/bin/clang
WORKDIR /src
COPY Makefile workspace.blood package.lock ./
COPY tools/ tools/
COPY lib/ lib/
COPY examples/ examples/
COPY tests/ tests/
COPY docs/client.md docs/client.md
RUN make setup-blood setup-native doctor sdk-build && \
    for app in filter invoke methods worker; do \
      readelf -d "dist/$app" | grep NEEDED || exit 1; \
    done

# Optional isolated protocol peer. Nothing from this stage enters the module.
FROM ${BASE} AS peer
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y \
    --no-install-recommends python3 openssl && rm -rf /var/lib/apt/lists/*
WORKDIR /peer
COPY tools/ tools/
USER 10001:10001
ENTRYPOINT ["python3", "-E", "-s", "-B", "-u", "tools/image_peer.py"]

FROM ${BASE} AS runtime
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y \
    --no-install-recommends libcurl4t64 libssl3t64 libuuid1 && \
    rm -rf /var/lib/apt/lists/*
COPY --from=build --chmod=0555 /src/dist/filter /src/dist/invoke /src/dist/methods /src/dist/worker /opt/module/
COPY --from=build /src/dist/native/sdk/licenses/ /usr/share/doc/azure_iot/native/
COPY LICENSE /usr/share/doc/azure_iot/LICENSE
COPY --from=build /root/.blood/toolchains/v0.0.30/LICENSE /root/.blood/toolchains/v0.0.30/THIRD-PARTY-NOTICES.md /root/.blood/toolchains/v0.0.30/UNICODE-LICENSE.txt /usr/share/doc/azure_iot/blood/
RUN for app in /opt/module/*; do ldd "$app" && ! ldd "$app" | grep 'not found' || exit 1; done
USER 10001:10001
ENTRYPOINT ["/opt/module/filter"]

# Explicit test target only. Keep the shipped module stage last.
FROM runtime AS acceptance
COPY --from=build --chmod=0555 /src/dist/exercise /opt/module/exercise
ENTRYPOINT ["/opt/module/exercise", "acceptance"]

FROM runtime AS module

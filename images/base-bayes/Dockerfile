# syntax=docker/dockerfile:1.26@sha256:ecfaec9ed6d810b56388c508f4121597bfbba70d41a6dfeee4d8cad5f295fc32
#
# mapi/base-bayes - the PyMC runner image (plan §7 tier T0, §8.1 container, §8.5 caches).
#
# Ships mapi-runner (supervisor + worker harness) with the SDK, built-in steps, plot recipes,
# mapi-pymc and the PyMC plugins (mmm.*, tabular.*, sci.*). It is the image of the Cloud Run Jobs
# and of the docker executor; `ENTRYPOINT` is the runner. Build from the repository root:
#
#   docker build -f images/base-bayes/Dockerfile -t mapi/base-bayes:0.16.0 .
#   docker build -f images/base-bayes/Dockerfile --target worker -t mapi/worker:0.16.0 .
#
# Targets: `runtime` (default, last stage) and `worker` (the compose orchestrator image:
# runtime + every plugin + mapi-server, running the local-process executor).
# See docs/operations/docker.md.

# Base images, pinned by digest (resolved 2026-10-15; refresh with `make docker-pin`).
ARG PYTHON_IMAGE=python:3.12-slim-trixie@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.5.13@sha256:ea61e006cfec0e8d81fae901ad703e09d2c6cf1aa58abcb6507d124b50286f9f

# ------------------------------------------------------------------- image-specific settings
ARG MAPI_IMAGE_NAME=base-bayes
ARG MAPI_DESCRIPTION="modeling-api runner: PyMC models (mmm.* on mmm-framework, tabular.*), steps and plot recipes"
# mapi-jax (CPU jax, flax, optax): the dl.embed step runs in front of the tabular.* heads.
ARG MAPI_PACKAGES="mapi-runner mapi-steps mapi-pymc[pathfinder] mapi-plugin-mmm mapi-plugin-tabular mapi-plugin-science mapi-jax"
# xgboost pulls a 300 MB NVIDIA NCCL wheel on Linux; it is only used for multi-GPU training.
ARG MAPI_NO_INSTALL="nvidia-nccl-cu13"
# PyTensor compiles C at run time, so the Bayesian images need a C++ compiler.
ARG MAPI_APT_PACKAGES="tini g++"
ARG MAPI_ASSERT_PRESENT="mapi-runner mapi-sdk mapi-spec mapi-steps mapi-plots mapi-pymc mapi-plugin-mmm mapi-plugin-tabular mapi-plugin-science mapi-workflows mmm-framework statsmodels scipy h5py h5netcdf pymc pytensor nutpie pymc-extras numpyro jax vl-convert-python pillow mapi-jax flax optax python-pptx reportlab pypdf"
ARG MAPI_ASSERT_ABSENT="mapi-server mapi-gcs-shim mapi-plugin-ts mapi-plugin-causal nvidia-nccl-cu13 lightgbm catboost"

# ===================================== shared runner build: part 1 (identical in base-* images)
ARG VERSION=0.0.0-dev
ARG VCS_REF=unknown
ARG BUILD_DATE=1970-01-01T00:00:00Z

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS python-base
ENV LANG=C.UTF-8 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Only the workspace manifests: the dependency layer below is rebuilt when these change,
# not on every source edit (the RUN output is identical, so the COPY --from is cached).
FROM python-base AS manifests
COPY . /src
RUN find /src -type f ! -name pyproject.toml ! -name uv.lock -delete \
 && find /src -depth -type d -empty -delete

FROM python-base AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PROJECT_ENVIRONMENT=/opt/mapi/venv
WORKDIR /src
COPY images/common/install_packages.py /usr/local/lib/mapi/install_packages.py
COPY --from=manifests /src /src
ARG MAPI_PACKAGES
ARG MAPI_NO_INSTALL
RUN --mount=type=cache,target=/root/.cache/uv,sharing=locked \
    python3 /usr/local/lib/mapi/install_packages.py --deps-only ${MAPI_PACKAGES} \
      --no-install ${MAPI_NO_INSTALL}
COPY . /src
RUN --mount=type=cache,target=/root/.cache/uv,sharing=locked \
    python3 /usr/local/lib/mapi/install_packages.py ${MAPI_PACKAGES} \
      --no-install ${MAPI_NO_INSTALL}

FROM python-base AS runtime-base
ARG MAPI_APT_PACKAGES
# XLA (jax) settings: empty unless the image sets them (base-dl: no GPU memory preallocation,
# deterministic GPU ops). XLA_* are on the worker-environment allow-list.
ARG MAPI_XLA_PREALLOCATE
ARG MAPI_XLA_FLAGS
# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get install -y --no-install-recommends ${MAPI_APT_PACKAGES} \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 10001 mapi \
 && useradd --system --uid 10001 --gid mapi --home-dir /home/mapi --create-home \
      --shell /usr/sbin/nologin mapi
# HOME and every cache live under /tmp so the image runs with a read-only root filesystem
# (mount a tmpfs on /tmp). PYTENSOR_FLAGS, NUMBA_CACHE_DIR and HOME are on the runner's
# worker-environment allow-list (mapi_spec.run.WORKER_ENV_ALLOWLIST), so plugin code sees them.
ENV PATH=/opt/mapi/venv/bin:${PATH} \
    HOME=/tmp/mapi-home \
    MAPI_CACHE_SEED=/opt/mapi/cache \
    MAPI_CACHE_DIR=/tmp/mapi-cache \
    PYTENSOR_FLAGS=base_compiledir=/tmp/mapi-cache/pytensor \
    NUMBA_CACHE_DIR=/tmp/mapi-cache/numba \
    MPLCONFIGDIR=/tmp/mapi-cache/matplotlib \
    MPLBACKEND=Agg \
    XLA_PYTHON_CLIENT_PREALLOCATE=${MAPI_XLA_PREALLOCATE} \
    XLA_FLAGS=${MAPI_XLA_FLAGS}
COPY --chmod=0755 images/common/runner-entrypoint.sh /usr/local/bin/mapi-entrypoint
COPY --chmod=0644 images/common/healthcheck.py images/common/assert_dists.py \
     images/common/warm.py /opt/mapi/bin/
WORKDIR /home/mapi
# ============================================================ end of shared runner build: part 1

# ------------------------------------------------- worker target (base-bayes only, compose)
FROM builder AS worker-builder
ARG MAPI_NO_INSTALL
ARG MAPI_WORKER_PACKAGES="mapi-plugin-ts mapi-plugin-causal mapi-server[docker]"
RUN --mount=type=cache,target=/root/.cache/uv,sharing=locked \
    python3 /usr/local/lib/mapi/install_packages.py ${MAPI_WORKER_PACKAGES} \
      --no-install ${MAPI_NO_INSTALL}

FROM runtime-base AS worker
ARG VERSION
ARG VCS_REF
ARG BUILD_DATE
LABEL org.opencontainers.image.title="mapi/worker" \
      org.opencontainers.image.description="modeling-api orchestrator worker with the local-process executor and every built-in plugin (local/compose use only)" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.licenses="AGPL-3.0-only OR LicenseRef-mapi-commercial" \
      org.opencontainers.image.vendor="modeling-api" \
      org.opencontainers.image.base.name="python:3.12-slim-trixie" \
      io.mapi.image.role="worker" \
      io.mapi.image.user="10001"
COPY --from=worker-builder /opt/mapi/venv /opt/mapi/venv
COPY --chmod=0644 LICENSE.md LICENSE-APACHE.txt LICENSE-AGPL.txt COMMERCIAL-LICENSE.md \
     THIRD-PARTY-NOTICES.md /usr/share/doc/mapi/
# The image digest `mapi-server worker` keys the catalog by: sha256 of this uv.lock, the same
# value the mapi/server image (api) computes (Settings.resolve_image_digest).
COPY --chmod=0644 uv.lock /opt/mapi/uv.lock
# /var/lib/mapi/keys: mount point of the compose `keys` volume (the bundle-signing key the
# orchestrator's finalizer signs with; mounted read-only).
RUN install -d -o 10001 -g 10001 -m 0700 /var/lib/mapi/keys \
 && python -I /opt/mapi/bin/assert_dists.py \
      --present mapi-server mapi-runner mapi-pymc mapi-plugin-mmm mapi-plugin-ts \
                mapi-plugin-tabular mapi-plugin-science mapi-plugin-causal pymc-extras \
                mapi-sklearn docker \
      --absent nvidia-nccl-cu13 \
 && PYTENSOR_FLAGS=base_compiledir=/opt/mapi/cache/pytensor \
    NUMBA_CACHE_DIR=/opt/mapi/cache/numba HOME=/tmp/build-home \
    python -I /opt/mapi/bin/warm.py --out /opt/mapi --image worker \
 && rm -rf /tmp/build-home \
 && chmod -R a+rX,go-w /opt/mapi
USER 10001:10001
ENV MAPI_EXECUTOR=local-process \
    MAPI_UV_LOCK_PATH=/opt/mapi/uv.lock
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD ["python", "-I", "/opt/mapi/bin/healthcheck.py", "env-tcp", "DATABASE_URL", "MAPI_GCS_ENDPOINT"]
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/mapi-entrypoint"]
CMD ["mapi-server", "worker"]

# ===================================== shared runner build: part 2 (identical in base-* images)
FROM runtime-base AS runtime
ARG MAPI_IMAGE_NAME
ARG MAPI_DESCRIPTION
ARG MAPI_ASSERT_PRESENT
ARG MAPI_ASSERT_ABSENT
ARG VERSION
ARG VCS_REF
ARG BUILD_DATE
LABEL org.opencontainers.image.title="mapi/${MAPI_IMAGE_NAME}" \
      org.opencontainers.image.description="${MAPI_DESCRIPTION}" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.licenses="AGPL-3.0-only OR LicenseRef-mapi-commercial" \
      org.opencontainers.image.vendor="modeling-api" \
      org.opencontainers.image.base.name="python:3.12-slim-trixie" \
      io.mapi.image.role="runner" \
      io.mapi.image.user="10001" \
      io.mapi.catalog="/opt/mapi/catalog.json"
COPY --from=builder /opt/mapi/venv /opt/mapi/venv
COPY --chmod=0644 LICENSE.md LICENSE-APACHE.txt LICENSE-AGPL.txt COMMERCIAL-LICENSE.md \
     THIRD-PARTY-NOTICES.md /usr/share/doc/mapi/
# Fail the build if the environment is not what this image promises, then export the static
# catalog (+ digest) and bake the PyTensor/Numba caches read-only into /opt/mapi/cache.
RUN python -I /opt/mapi/bin/assert_dists.py \
      --present ${MAPI_ASSERT_PRESENT} --absent ${MAPI_ASSERT_ABSENT} \
 && PYTENSOR_FLAGS=base_compiledir=/opt/mapi/cache/pytensor \
    NUMBA_CACHE_DIR=/opt/mapi/cache/numba HOME=/tmp/build-home \
    python -I /opt/mapi/bin/warm.py --out /opt/mapi --image "${MAPI_IMAGE_NAME}" \
 && rm -rf /tmp/build-home \
 && chmod -R a+rX,go-w /opt/mapi
USER 10001:10001
# A runner container is a batch job: this only confirms the runner still imports.
HEALTHCHECK --interval=5m --timeout=30s --start-period=1m --retries=2 \
  CMD ["python", "-I", "/opt/mapi/bin/healthcheck.py", "import", "mapi_runner"]
STOPSIGNAL SIGTERM
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/mapi-entrypoint"]
CMD ["mapi-runner"]
# ============================================================ end of shared runner build: part 2

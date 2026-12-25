# Hermes Agent gateway image with the Hindsight memory provider bundled in.
#
# The upstream image does not ship the Hindsight integration, and the plugin
# catalog is fetched at runtime. Vendoring the integration at a verified commit
# keeps the provider code pinned for review and installs its dependencies at
# build time. Runtime lazy installs must be explicitly disabled in deployment
# config with security.allow_lazy_installs: false; upstream allows them by default.
#
# Upstream facts this relies on (hermes-agent v0.23.4, revision 8fc03744473):
#   * The standard image ships the gateway, the hermes webapp command, and
#     the browser bundle at /opt/hermes/apps/desktop/dist-webapp.
#   * Hermes lives at /opt/hermes and uses Python 3.14.9 in a PM-managed sealed
#     venv at /opt/hermes/.venv. PM runs its own pinned uv.
#   * Bundled memory providers are discovered under /opt/hermes/plugins/memory/
#     (outside HERMES_HOME=/opt/data, so they survive the data volume mount).
#   * docker.build_agent reassembles source bindings and launchers after the
#     dependency install. See README.md for lock regeneration and validation.
#
# Derived image dependency policy:
#   * PM installs exactly what the provider's own pyproject.toml declares (including
#     hindsight-embed, which local_external never starts), from the hash-pinned uv.lock.
#   * uv.lock is PM's workspace lock seeded with core's, so shared packages keep the base
#     versions. The build fails if any package of the base image changes version.
#   * provider-environment.py records PM's stamp, so Hermes reports the provider as installed.

ARG HERMES_IMAGE=docker.io/nousresearch/hermes-agent:v0.23.4@sha256:ef0650d523ee1b5ab32c779acabc446d9936869a9932591553688a62bcf0c42f

# Hindsight integration revision (vectorize-io/hindsight): tag integrations/hermes/v2.1.3.
# Regenerate uv.lock with every bump, and check the provider's changelog for new defaults.
ARG HINDSIGHT_INTEGRATION_REVISION=605f5a9b51ca84a01efe8785b1323ee8170b7ba4

FROM ${HERMES_IMAGE} AS integration

ARG HINDSIGHT_INTEGRATION_REVISION

RUN set -eux; \
    git init -q /src; \
    git -C /src remote add origin https://github.com/vectorize-io/hindsight.git; \
    git -C /src fetch -q --depth 1 origin "${HINDSIGHT_INTEGRATION_REVISION}"; \
    git -C /src checkout -q --detach FETCH_HEAD; \
    test "$(git -C /src rev-parse HEAD)" = "${HINDSIGHT_INTEGRATION_REVISION}"; \
    rm -rf /src/.git

FROM ${HERMES_IMAGE} AS provider

ARG HINDSIGHT_INTEGRATION_REVISION

LABEL org.opencontainers.image.source="https://github.com/koji-genba/homelab" \
    org.opencontainers.image.title="Hermes Agent (Hindsight memory provider)" \
    org.opencontainers.image.description="Hermes Agent gateway for the homelab Agent VM, with the Hindsight memory provider vendored at a pinned revision" \
    org.opencontainers.image.licenses="MIT" \
    org.opencontainers.image.revision="${HINDSIGHT_INTEGRATION_REVISION}"

# Keep remote MEDIA delivery working after the handler clears its session context.
# Accept backend-owned cwd paths when moving a session to a project.
# Present recalled memory as records about the user, not the agent's own experience,
# and keep the leaked-note stripper matching the new wording.
# Route the memory provider tools that its config turns on (hindsight_create_page).
# Wait 12 seconds instead of 8 for automatic recall before dropping it.
# Fail on upstream drift; remove each patch when the pinned base includes its fix.
COPY patches/0001-remote-media-session-key.patch patches/0002-remote-workspace-move.patch patches/0003-memory-context-note.patch patches/0004-memory-provider-tool-routing.patch patches/0005-memory-prefetch-timeout.patch /tmp/hermes-patches/

RUN set -eux; \
    cd /opt/hermes; \
    git apply --check /tmp/hermes-patches/*.patch; \
    git apply /tmp/hermes-patches/*.patch; \
    rm -f /tmp/hermes-patches/*.patch \
        gateway/__pycache__/media_fetch.*.pyc gateway/platforms/__pycache__/base.*.pyc \
        gateway/__pycache__/session_mutation_policy.*.pyc gateway/__pycache__/session_policy.*.pyc \
        agent/__pycache__/memory_context.*.pyc agent/__pycache__/memory_manager.*.pyc session_rules/__pycache__/turns.*.pyc; \
    /opt/hermes/.venv/bin/python -m compileall -q -f \
        gateway/media_fetch.py gateway/platforms/base.py gateway/session_mutation_policy.py gateway/session_policy.py agent/memory_context.py agent/memory_manager.py session_rules/turns.py

COPY --from=integration /src/hindsight-integrations/hermes/ /opt/hermes/plugins/memory/hindsight/
RUN rm -rf /opt/hermes/plugins/memory/hindsight/tests

# Regenerate the committed lock: docker build --target lock --output . (see README.md).
FROM provider AS resolve
COPY provider-environment.py /tmp/hindsight-build/
RUN /opt/hermes/.venv/bin/python /tmp/hindsight-build/provider-environment.py lock /tmp/uv.lock

FROM scratch AS lock
COPY --from=resolve /tmp/uv.lock /uv.lock

# PM installs the provider's declared dependencies from the committed lock and records the
# matching stamp; the assembler then rebinds the source and launchers. Files and stamp are one
# layer: a later change to the provider tree would make the stamp stale.
FROM provider
COPY provider-environment.py uv.lock /tmp/hindsight-build/
RUN set -eux; \
    /opt/hermes/.venv/bin/python /tmp/hindsight-build/provider-environment.py install /tmp/hindsight-build/uv.lock; \
    /opt/hermes/.venv/bin/python -m docker.build_agent; \
    /opt/hermes/.venv/bin/python -m compileall -q /opt/hermes/plugins/memory/hindsight; \
    rm -rf /tmp/hindsight-build /opt/hermes/.venv/.lock

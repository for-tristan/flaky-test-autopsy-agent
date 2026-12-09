# Flaky Test Autopsy Agent -- sandbox image
#
# This image is what the DockerSandbox spins up to reproduce flaky tests. It
# carries the most common runtimes so the agent can autopsy JS, TS and Python
# projects out of the box. For Go/Rust/etc extend the RUNTIME line below.

FROM node:18-bookworm-slim

# ---- Core tooling ---------------------------------------------------------
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        ca-certificates curl git bash build-essential python3 python3-pip python3-venv \
        jq toxiproxy-client tini \
 && rm -rf /var/lib/apt/lists/*

# ---- Python test tooling --------------------------------------------------
RUN pip3 install --no-cache-dir --break-system-packages \
        pytest pytest-repeat pytest-xdist requests

# ---- JS test tooling ------------------------------------------------------
RUN npm install -g jest@29

# ---- Agent itself (for the in-sandbox CLI) --------------------------------
WORKDIR /agent
COPY requirements.txt /agent/requirements.txt
RUN pip3 install --no-cache-dir --break-system-packages -r /agent/requirements.txt
COPY agent /agent/agent
COPY scripts /agent/scripts

# The sandbox runner expects to mount the target repo at /workspace.
WORKDIR /workspace

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["bash", "-lc"]

FROM vbio-mol1-runtime:1.0.4

ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV HTTP_PROXY=${HTTP_PROXY} HTTPS_PROXY=${HTTPS_PROXY}

RUN python3.12 -m pip install --no-cache-dir --index-url "${PIP_INDEX_URL}" --upgrade "torch>=2.11.0" \
    && python3.12 -m pip install --no-cache-dir --index-url "${PIP_INDEX_URL}" "esm>=3.5.1"

ENV HTTP_PROXY= HTTPS_PROXY=

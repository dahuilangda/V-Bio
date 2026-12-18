FROM python:3.12.12-slim-bookworm

ARG PIP_INDEX_URL=https://pypi.org/simple
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cu130

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/runtime

COPY requirements.txt /tmp/requirements.txt
COPY capabilities/peptide_lm/requirements-esm3.txt /tmp/requirements-esm3.txt
RUN pip install --index-url "${TORCH_INDEX_URL}" --no-deps "torch==2.11.0+cu130" \
    && pip install --index-url "${PIP_INDEX_URL}" \
        -r /tmp/requirements-esm3.txt -r /tmp/requirements.txt \
    && rm -f /tmp/requirements.txt /tmp/requirements-esm3.txt

CMD ["python", "--version"]

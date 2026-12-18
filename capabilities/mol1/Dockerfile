FROM nvidia/cuda:12.4.1-cudnn-runtime-ubuntu22.04

ARG HTTP_PROXY
ARG HTTPS_PROXY
ENV DEBIAN_FRONTEND=noninteractive \
    HTTP_PROXY=${HTTP_PROXY} HTTPS_PROXY=${HTTPS_PROXY} \
    http_proxy=${HTTP_PROXY} https_proxy=${HTTPS_PROXY}

RUN apt-get update && apt-get install -y --no-install-recommends \
        software-properties-common git curl ca-certificates gcc \
    && add-apt-repository -y ppa:deadsnakes/ppa \
    && apt-get update && apt-get install -y --no-install-recommends \
        python3.12 python3.12-venv python3.12-dev libxrender1 libxext6 libsm6 kalign \
    && rm -rf /var/lib/apt/lists/* \
    && curl -sS https://bootstrap.pypa.io/get-pip.py | python3.12

COPY Mol-1-source /workspace/Mol-1
COPY mol1_predict.py /workspace/capabilities/mol1/mol1_predict.py
RUN python3.12 -m pip install --no-cache-dir "/workspace/Mol-1[cuda12]"

ENV HTTP_PROXY= HTTPS_PROXY= http_proxy= https_proxy= \
    MOL_ROOT_DIR=/cache LAYERNORM_TYPE=torch

WORKDIR /workspace
CMD ["python3.12"]

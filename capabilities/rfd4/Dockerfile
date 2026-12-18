FROM rfd4-proteina:cu13

COPY rfd4_generate.py /app/rfd4_generate.py
COPY examples /app/examples

WORKDIR /workspace
ENTRYPOINT ["python", "/app/rfd4_generate.py"]

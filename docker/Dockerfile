FROM python:3.14.3-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN useradd --create-home --shell /usr/sbin/nologin appuser

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY midpoint_mcp_server.py /app/midpoint_mcp_server.py

USER appuser

ENTRYPOINT ["python", "/app/midpoint_mcp_server.py"]

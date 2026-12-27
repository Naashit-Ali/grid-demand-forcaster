# One image for the jobs, the API and the dashboard. compose.yaml picks the command.
FROM python:3.12-slim

# LightGBM needs the OpenMP runtime.
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH" \
    MLFLOW_DISABLE_TELEMETRY=true

# Dependencies first: this slow layer is reused until pyproject.toml or uv.lock changes.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra dashboard --no-install-project

COPY src ./src
COPY dashboard ./dashboard
COPY .streamlit ./.streamlit
RUN uv sync --frozen --no-dev --extra dashboard

CMD ["sh", "-c", "uvicorn grid_demand.api:app --host 0.0.0.0 --port ${PORT:-8000}"]

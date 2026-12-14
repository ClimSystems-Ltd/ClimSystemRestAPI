FROM python:3.11-slim

ARG PROJECT_VERSION=0.1.0

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

ENV PROJECT_VERSION=${PROJECT_VERSION}

WORKDIR /app

RUN pip install --no-cache-dir --upgrade pip

COPY pyproject.toml README.md ./
COPY src ./src

# Install the package (runtime deps come from pyproject.toml)
RUN pip install --no-cache-dir .

EXPOSE 8000

CMD ["uvicorn", "climsystem_restapi.main:app", "--host", "0.0.0.0", "--port", "8000"]

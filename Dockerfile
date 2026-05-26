FROM python:3.11-slim

ARG PROJECT_VERSION=0.1.0

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

ENV PROJECT_VERSION=${PROJECT_VERSION}

WORKDIR /app

RUN pip install --no-cache-dir --upgrade pip

# Install system packages required to build some scientific packages if wheels
# are not available on the target platform. This is optional but prevents
# runtime ModuleNotFoundError when packages like numpy are compiled from source.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       build-essential \
       gcc \
       gfortran \
       libopenblas-dev \
       liblapack-dev \
         # system libraries required by GDAL/PROJ for rasterio and geospatial libs
         gdal-bin \
         libgdal-dev \
         libproj-dev \
         proj-bin \
         proj-data \
         pkg-config \
         libgeos-dev \
         libjpeg-dev \
         libpng-dev \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY src ./src

# Install the package (runtime deps come from pyproject.toml)
RUN pip install --no-cache-dir .

EXPOSE 8000

CMD ["uvicorn", "climsystem_restapi.main:app", "--host", "0.0.0.0", "--port", "8000"]

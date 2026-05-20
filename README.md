# ClimSystem Rest API

Enterprise-grade FastAPI scaffold for climate data delivery.

## Structure

```text
src/climsystem_restapi/
	api/        # versioned API routes
	core/       # settings and shared app configuration
	db/         # database session and base metadata
	models/     # SQLAlchemy models
	repositories/ # persistence access layer
	schemas/    # Pydantic request/response models
	services/   # business logic
tests/        # automated tests
```

## Run locally

```bash
python -m pip install -e .[dev]
uvicorn climsystem_restapi.main:app --reload
```

## Endpoints

- `GET /` service metadata
- `GET /api/v1/health/` health check


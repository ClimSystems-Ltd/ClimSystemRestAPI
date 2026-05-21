from pydantic import BaseModel


class BlobReadResponse(BaseModel):
    blob_name: str
    content: str
    encoding: str
    content_type: str | None = None
    size: int


class BlobReadRequest(BaseModel):
    blob_name: str
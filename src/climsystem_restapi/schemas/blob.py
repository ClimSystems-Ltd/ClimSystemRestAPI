from pydantic import BaseModel, Field


class BlobReadResponse(BaseModel):
    blob_name: str
    content: str
    encoding: str
    content_type: str | None = None
    size: int


class BlobReadRequest(BaseModel):
    blob_name: str


class RegionDataRequest(BaseModel):
    zarr_path: list[str] = Field(default_factory=list)
    year: list[int] = Field(default_factory=list)
    month: list[int] = Field(default_factory=list)
    cat: list[str] = Field(default_factory=list)
    hrs: list[int] = Field(default_factory=list)
    ari: list[int] = Field(default_factory=list)
    ssp: list[str] = Field(default_factory=list)
    pth: list[int] = Field(default_factory=list)
    depth: list[int] = Field(default_factory=list)
    variable: list[str] = Field(default_factory=list)
    lon: list[float] = Field(default_factory=list)
    lat: list[float] = Field(default_factory=list)
    kind: list[str] = Field(default_factory=list)
    nscore: int = 10
    format: str = "json"
    compress: str = "no"
    region: str = "*"
    blob_name: str | None = None
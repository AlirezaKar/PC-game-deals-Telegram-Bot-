"""Defensive DTOs for Epic's public storefront promotions response.

This is an undocumented storefront endpoint, not a stable developer API. Unknown
fields are ignored; the expected catalogue envelope is mandatory and a changed
response envelope is surfaced as a schema error.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class EpicDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class EpicSearchStoreDTO(EpicDTO):
    elements: list[Any]


class EpicCatalogDTO(EpicDTO):
    search_store: EpicSearchStoreDTO = Field(alias="searchStore")


class EpicDataDTO(EpicDTO):
    catalog: EpicCatalogDTO = Field(alias="Catalog")


class EpicPromotionsResponseDTO(EpicDTO):
    data: EpicDataDTO


class EpicProductDTO(EpicDTO):
    id: str
    title: str
    offer_type: str | None = Field(default=None, alias="offerType")
    product_type: str | None = Field(default=None, alias="productType")
    product_slug: str | None = Field(default=None, alias="productSlug")
    url_slug: str | None = Field(default=None, alias="urlSlug")
    namespace: str | None = None
    description: str | None = None
    price: dict[str, Any] | None = None
    promotions: dict[str, Any] | None = None

    @model_validator(mode="after")
    def has_title_and_identity(self) -> "EpicProductDTO":
        if not self.title.strip() or not self.id.strip():
            raise ValueError("Epic product title and ID must not be empty")
        return self

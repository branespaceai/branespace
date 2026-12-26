"""Responses for private HTTP operations that must not be cached."""

from __future__ import annotations

from typing import NoReturn

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel


def no_store_model(response: BaseModel) -> JSONResponse:
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers={"Cache-Control": "no-store"},
    )


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers={"Cache-Control": "no-store"},
    )

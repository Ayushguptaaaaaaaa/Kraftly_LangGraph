"""Local design photos behind signed, expiring links (PHOTO_STORAGE=local). Links are made by
app.core.storage for signed-in users of the photo's shop; there is no listing and no unsigned access."""
from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse, Response

from app.core.storage import LocalStore, content_type, photos, verify

media = APIRouter(include_in_schema=False)


@media.get("/media/photos/{key:path}")
def photo(key: str, e: int = Query(0), s: str = Query("")) -> Response:
    store = photos()
    path = store.file(key) if isinstance(store, LocalStore) and verify(key, e, s) else None
    if path is None:
        return Response(status_code=404)          # bad / expired signature looks the same as a missing photo
    return FileResponse(path, media_type=content_type(key), headers={"Cache-Control": "private, max-age=3600"})

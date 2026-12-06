import json
from fastapi import APIRouter, BackgroundTasks, Depends, Request, Query, HTTPException, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session
from sqlalchemy import String, asc, cast, desc, or_
from app.database import get_db
from app.models import MediaItem
from app.auth import require_auth
from app.config import TMDB_API_KEY as ENV_TMDB_API
from app.i18n import get_current_language, translate
from app.metadata_service import (
    _parse_metadata_json,
    get_api_key,
    get_or_update_metadata,
    get_tmdb_sync_status,
    sync_missing_tmdb_metadata,
    tmdb_sync_lock,
)
from app.templating import render_template

router = APIRouter()


def _extract_poster_url(item: MediaItem) -> str | None:
    meta = _parse_metadata_json(item.metadata_json)
    if meta:
        return meta.get("poster_url") or None
    return None


def filter_and_sort_media(
    query,
    q: str = "",
    res: str = "",
    subs: str = "",
    sort: str = "title_asc",
):
    if q:
        clean_q = q.strip()
        search_pattern = f"%{clean_q}%"
        conditions = [
            MediaItem.title.ilike(search_pattern),
            MediaItem.original_filename.ilike(search_pattern),
            cast(MediaItem.year, String).ilike(search_pattern),
        ]
        query = query.filter(or_(*conditions))

    if res:
        query = query.filter(MediaItem.resolution == res)

    if subs == "with":
        query = query.filter(MediaItem.has_subtitles == True)
    elif subs == "without":
        query = query.filter(MediaItem.has_subtitles == False)

    if sort == "title_asc":
        query = query.order_by(asc(MediaItem.title))
    elif sort == "title_desc":
        query = query.order_by(desc(MediaItem.title))
    elif sort == "year_desc":
        query = query.order_by(desc(MediaItem.year).nullslast(), asc(MediaItem.title))
    elif sort == "year_asc":
        query = query.order_by(asc(MediaItem.year).nullslast(), asc(MediaItem.title))
    elif sort == "recent":
        query = query.order_by(desc(MediaItem.created_at))

    return query


def _apply_status_and_posters(
    items: list[MediaItem],
    status_filter: str = "",
    subs: str = "",
) -> tuple[list[MediaItem], dict[int, str | None]]:
    """Aplica filtro de status (Todos, Sem Capa, Sem Legenda) e extrai URLs de capa."""
    effective_status = status_filter
    if not effective_status and subs == "without":
        effective_status = "no_subs"

    poster_urls: dict[int, str | None] = {}
    filtered: list[MediaItem] = []

    for item in items:
        poster = _extract_poster_url(item)
        if effective_status == "no_cover" and poster:
            continue
        if effective_status == "no_subs" and item.has_subtitles:
            continue
        poster_urls[item.id] = poster
        filtered.append(item)

    return filtered, poster_urls


def _render_category_list(
    request: Request,
    db: Session,
    user,
    category: str,
    title_key: str,
    q: str,
    res: str,
    subs: str,
    status_filter: str,
    sort: str,
):
    lang = get_current_language(request, db)
    base_query = db.query(MediaItem).filter(MediaItem.category == category)
    total_count = base_query.count()
    raw_items = filter_and_sort_media(base_query, q, res, subs, sort).all()
    items, poster_urls = _apply_status_and_posters(raw_items, status_filter, subs)

    effective_status = status_filter or ("no_subs" if subs == "without" else "")

    return render_template(request, "media_list.html", {
        "user": user,
        "category_title": translate(title_key, lang),
        "category": category,
        "items": items,
        "poster_urls": poster_urls,
        "total_count": total_count,
        "filtered_count": len(items),
        "q": q,
        "res": res,
        "subs": subs,
        "status_filter": effective_status,
        "sort": sort,
    })


@router.get("/movies", response_class=HTMLResponse)
async def list_movies(
    request: Request,
    q: str = Query("", description="Busca por título ou ano"),
    res: str = Query("", description="Filtro de resolução"),
    subs: str = Query("", description="Filtro de legendas (with/without)"),
    status_filter: str = Query("", alias="status", description="Filtro por status (no_cover/no_subs)"),
    sort: str = Query("title_asc", description="Ordenação"),
    user=Depends(require_auth),
    db: Session = Depends(get_db),
):
    return _render_category_list(request, db, user, "movie", "list.movies_title", q, res, subs, status_filter, sort)


@router.get("/series", response_class=HTMLResponse)
async def list_series(
    request: Request,
    q: str = Query("", description="Busca por título ou ano"),
    res: str = Query("", description="Filtro de resolução"),
    subs: str = Query("", description="Filtro de legendas"),
    status_filter: str = Query("", alias="status", description="Filtro por status (no_cover/no_subs)"),
    sort: str = Query("title_asc", description="Ordenação"),
    user=Depends(require_auth),
    db: Session = Depends(get_db),
):
    return _render_category_list(request, db, user, "series", "list.series_title", q, res, subs, status_filter, sort)


@router.get("/shows", response_class=HTMLResponse)
async def list_shows(
    request: Request,
    q: str = Query("", description="Busca por título ou ano"),
    res: str = Query("", description="Filtro de resolução"),
    subs: str = Query("", description="Filtro de legendas"),
    status_filter: str = Query("", alias="status", description="Filtro por status (no_cover/no_subs)"),
    sort: str = Query("title_asc", description="Ordenação"),
    user=Depends(require_auth),
    db: Session = Depends(get_db),
):
    return _render_category_list(request, db, user, "show", "list.shows_title", q, res, subs, status_filter, sort)


@router.get("/media/{item_id}", response_class=HTMLResponse)
async def media_detail(
    item_id: int,
    request: Request,
    user=Depends(require_auth),
    db: Session = Depends(get_db),
):
    item = db.query(MediaItem).filter(MediaItem.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item multimídia não encontrado.")

    lang = get_current_language(request, db)
    metadata = await get_or_update_metadata(item, db, language=lang)

    subtitles_list = []
    if item.subtitle_paths:
        try:
            subtitles_list = json.loads(item.subtitle_paths)
        except Exception:
            subtitles_list = []

    size_mb = round(item.file_size_bytes / (1024 * 1024), 1) if item.file_size_bytes else 0
    size_gb = round(item.file_size_bytes / (1024 * 1024 * 1024), 2) if item.file_size_bytes else 0
    formatted_size = f"{size_gb} GB ({size_mb} MB)" if size_gb >= 1.0 else f"{size_mb} MB"

    return render_template(request, "media_detail.html", {
        "user": user,
        "item": item,
        "meta": metadata,
        "subtitles_list": subtitles_list,
        "formatted_size": formatted_size,
    })


@router.post("/media/{item_id}/refresh")
async def refresh_media_metadata(
    item_id: int,
    request: Request,
    user=Depends(require_auth),
    db: Session = Depends(get_db),
):
    item = db.query(MediaItem).filter(MediaItem.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item não encontrado.")

    lang = get_current_language(request, db)
    await get_or_update_metadata(item, db, force_refresh=True, language=lang)
    return RedirectResponse(url=f"/media/{item_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/api/metadata/sync-tmdb")
async def trigger_tmdb_batch_sync(
    request: Request,
    background_tasks: BackgroundTasks,
    force: bool = Query(False, description="Forçar re-sincronização mesmo para itens já com TMDB"),
    user=Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Inicia a sincronização em lote de capas e metadados faltantes no TMDB em segundo plano."""
    tmdb_key = get_api_key(db, "tmdb_api_key", ENV_TMDB_API)
    if not tmdb_key:
        return JSONResponse(
            {
                "started": False,
                "message": "Chave da API do TMDB não configurada.",
                "status": get_tmdb_sync_status(),
            },
            status_code=400,
        )

    if tmdb_sync_lock.locked():
        return JSONResponse({
            "started": False,
            "message": "Sincronização em lote do TMDB já está em andamento.",
            "status": get_tmdb_sync_status(),
        })

    lang = get_current_language(request, db)
    background_tasks.add_task(sync_missing_tmdb_metadata, force, lang)
    return JSONResponse({
        "started": True,
        "message": "Sincronização em lote do TMDB iniciada em segundo plano.",
        "status": get_tmdb_sync_status(),
    })


@router.get("/api/metadata/sync-tmdb/status")
async def tmdb_batch_sync_status(user=Depends(require_auth)):
    """Retorna o progresso atual da sincronização em lote do TMDB."""
    return JSONResponse(get_tmdb_sync_status())

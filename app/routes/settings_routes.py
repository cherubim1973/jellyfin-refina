import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, Request, Form, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import Setting
from app.auth import require_auth
from app.config import GEMINI_API_KEY as ENV_GEMINI_API, TMDB_API_KEY as ENV_TMDB_API
from app.i18n import (
    LANGUAGE_COOKIE_NAME,
    get_current_language,
    normalize_language,
    set_language_in_db,
    translate,
)
from app.metadata_service import sync_missing_tmdb_metadata, tmdb_sync_lock
from app.routes.directories_routes import get_setting_value, set_setting_value
from app.templating import render_template

router = APIRouter()

@router.get("/settings", response_class=HTMLResponse)
async def settings_page(
    request: Request,
    user=Depends(require_auth),
    db: Session = Depends(get_db)
):
    gemini_key = get_setting_value(db, "gemini_api_key", ENV_GEMINI_API)
    tmdb_key = get_setting_value(db, "tmdb_api_key", ENV_TMDB_API)

    return render_template(request, "settings.html", {
        "user": user,
        "gemini_api_key": gemini_key,
        "tmdb_api_key": tmdb_key,
        "message": None,
        "error": None
    })

@router.post("/settings")
async def save_settings(
    request: Request,
    background_tasks: BackgroundTasks,
    gemini_api_key: str = Form(""),
    tmdb_api_key: str = Form(""),
    user=Depends(require_auth),
    db: Session = Depends(get_db)
):
    set_setting_value(db, "gemini_api_key", gemini_api_key.strip())
    set_setting_value(db, "tmdb_api_key", tmdb_api_key.strip())

    effective_tmdb = tmdb_api_key.strip() or ENV_TMDB_API.strip()
    if effective_tmdb and not tmdb_sync_lock.locked():
        background_tasks.add_task(sync_missing_tmdb_metadata, False)

    lang = get_current_language(request, db)
    return render_template(request, "settings.html", {
        "user": user,
        "gemini_api_key": gemini_api_key.strip(),
        "tmdb_api_key": tmdb_api_key.strip(),
        "message": translate("settings.msg_saved", lang),
        "error": None
    })


def _apply_language_redirect(request: Request, db: Session, lang: str, next_url: str | None = None) -> RedirectResponse:
    normalized = set_language_in_db(db, lang)
    target = next_url or request.headers.get("referer") or "/dashboard"
    if not target.startswith("/"):
        # Evita open redirect mantendo apenas caminhos internos se vier de referer completo
        from urllib.parse import urlparse
        parsed = urlparse(target)
        target = parsed.path + (f"?{parsed.query}" if parsed.query else "") or "/dashboard"
    response = RedirectResponse(url=target, status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        key=LANGUAGE_COOKIE_NAME,
        value=normalized,
        max_age=60 * 60 * 24 * 365,
        httponly=False,
        samesite="lax",
    )
    return response


@router.post("/language")
async def change_language_post(
    request: Request,
    lang: str = Form(...),
    next_url: str = Form(""),
    user=Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Atualiza o idioma preferido no SQLite e no cookie de sessão."""
    return _apply_language_redirect(request, db, lang, next_url.strip() or None)


@router.get("/language/{lang}")
async def change_language_get(
    lang: str,
    request: Request,
    user=Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Atalho GET para troca de idioma mantendo retorno para a página atual."""
    return _apply_language_redirect(request, db, lang)

@router.post("/api/settings/test-tmdb")
async def test_tmdb_key(
    request: Request,
    user=Depends(require_auth),
    db: Session = Depends(get_db)
):
    key = get_setting_value(db, "tmdb_api_key", ENV_TMDB_API)
    if not key:
        return JSONResponse({"success": False, "message": "Nenhuma chave TMDB configurada."})

    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(f"https://api.themoviedb.org/3/configuration?api_key={key}")
            if resp.status_code == 200:
                return JSONResponse({"success": True, "message": "Conexão com TMDB API bem-sucedida!"})
            else:
                return JSONResponse({"success": False, "message": f"TMDB retornou erro: HTTP {resp.status_code}"})
    except Exception as e:
        return JSONResponse({"success": False, "message": f"Erro de conexão com TMDB: {str(e)}"})

@router.post("/api/settings/test-gemini")
async def test_gemini_key(
    request: Request,
    user=Depends(require_auth),
    db: Session = Depends(get_db)
):
    key = get_setting_value(db, "gemini_api_key", ENV_GEMINI_API)
    if not key:
        return JSONResponse({"success": False, "message": "Nenhuma chave Gemini configurada."})

    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={key}"
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                return JSONResponse({"success": True, "message": "Conexão com Google Gemini API bem-sucedida!"})
            else:
                return JSONResponse({"success": False, "message": f"Gemini retornou erro: HTTP {resp.status_code}"})
    except Exception as e:
        return JSONResponse({"success": False, "message": f"Erro de conexão com Gemini: {str(e)}"})

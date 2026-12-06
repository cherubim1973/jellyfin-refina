import asyncio
import json
import logging
import urllib.parse
from datetime import datetime
import httpx
from sqlalchemy.orm import Session
from app.config import GEMINI_API_KEY as ENV_GEMINI_API, TMDB_API_KEY as ENV_TMDB_API
from app.database import SessionLocal
from app.i18n import DEFAULT_LANGUAGE, SUPPORTED_LANGUAGES, get_language_from_db, normalize_language
from app.models import Setting, MediaItem

logger = logging.getLogger(__name__)

# Estado e trava global para sincronização em lote de metadados TMDB
tmdb_sync_lock = asyncio.Lock()
tmdb_sync_status: dict = {
    "running": False,
    "total": 0,
    "processed": 0,
    "updated": 0,
    "failed": 0,
    "skipped": 0,
    "current_title": None,
    "started_at": None,
    "finished_at": None,
    "last_error": None,
}

GEMINI_FIELDS = ("gemini_enhanced", "gemini_synopsis", "trivia", "why_watch", "similar_titles")


def get_tmdb_sync_status() -> dict:
    """Retorna uma cópia do status atual da sincronização em lote do TMDB."""
    return dict(tmdb_sync_status)


def get_api_key(db: Session, key_name: str, env_fallback: str) -> str:
    """Busca chave de API no banco de dados primeiro, com fallback para variável de ambiente."""
    setting = db.query(Setting).filter(Setting.key == key_name).first()
    if setting and setting.value and setting.value.strip():
        return setting.value.strip()
    return env_fallback.strip()


def build_youtube_trailer_url(title: str, year: int | None = None, trailer_key: str | None = None) -> str:
    """Retorna URL direta do trailer no YouTube ou URL de busca precisa do trailer oficial."""
    if trailer_key:
        return f"https://www.youtube.com/watch?v={trailer_key}"
    query = f"{title} {year or ''} trailer oficial official trailer".strip()
    return f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}"


async def _tmdb_get_with_retry(
    client: httpx.AsyncClient,
    url: str,
    params: dict,
) -> httpx.Response:
    """Executa GET no TMDB com retry simples em caso de HTTP 429 (rate limit)."""
    resp = await client.get(url, params=params)
    if resp.status_code == 429:
        retry_after = min(int(resp.headers.get("Retry-After", "2") or 2), 5)
        await asyncio.sleep(retry_after)
        resp = await client.get(url, params=params)
    return resp


async def _fetch_tmdb_with_client(
    client: httpx.AsyncClient,
    title: str,
    year: int | None,
    category: str,
    api_key: str,
    language: str = DEFAULT_LANGUAGE,
) -> dict | None:
    lang = normalize_language(language)
    search_endpoint = "tv" if category == "series" else "movie"
    params = {
        "api_key": api_key,
        "query": title,
        "language": lang,
        "include_adult": "false",
    }
    if year:
        if category == "series":
            params["first_air_date_year"] = str(year)
        else:
            params["year"] = str(year)

    url = f"https://api.themoviedb.org/3/search/{search_endpoint}"
    resp = await _tmdb_get_with_retry(client, url, params)
    if resp.status_code != 200:
        return None

    results = resp.json().get("results", [])
    if not results and year:
        params.pop("year", None)
        params.pop("first_air_date_year", None)
        resp = await _tmdb_get_with_retry(client, url, params)
        if resp.status_code == 200:
            results = resp.json().get("results", [])

    if not results:
        return None

    best_match = results[0]
    tmdb_id = best_match.get("id")

    detail_url = f"https://api.themoviedb.org/3/{search_endpoint}/{tmdb_id}"
    detail_resp = await _tmdb_get_with_retry(
        client,
        detail_url,
        {"api_key": api_key, "language": lang, "append_to_response": "videos,credits"},
    )
    detail_data = detail_resp.json() if detail_resp.status_code == 200 else best_match

    overview = detail_data.get("overview")
    if not overview and lang != "en-US":
        en_resp = await _tmdb_get_with_retry(
            client,
            detail_url,
            {"api_key": api_key, "language": "en-US"},
        )
        if en_resp.status_code == 200:
            overview = en_resp.json().get("overview", "")

    trailer_key = None
    videos = detail_data.get("videos", {}).get("results", [])
    for v in videos:
        if v.get("site") == "YouTube" and v.get("type") in ["Trailer", "Teaser"]:
            trailer_key = v.get("key")
            break

    cast = []
    credits = detail_data.get("credits", {}).get("cast", [])
    for actor in credits[:8]:
        cast.append({
            "name": actor.get("name"),
            "character": actor.get("character"),
            "profile_path": (
                f"https://image.tmdb.org/t/p/w185{actor.get('profile_path')}"
                if actor.get("profile_path")
                else None
            ),
        })

    poster_path = detail_data.get("poster_path")
    backdrop_path = detail_data.get("backdrop_path")
    genres = [g.get("name") for g in detail_data.get("genres", []) if g.get("name")]
    release_date = detail_data.get("release_date") or detail_data.get("first_air_date") or ""

    fallback_overview = {
        "pt-BR": "Sinopse não disponível.",
        "en-US": "Synopsis unavailable.",
        "es-ES": "Sinopsis no disponible.",
    }.get(lang, "Sinopse não disponível.")

    return {
        "source": "tmdb",
        "language": lang,
        "tmdb_id": tmdb_id,
        "title": detail_data.get("title") or detail_data.get("name") or title,
        "original_title": detail_data.get("original_title") or detail_data.get("original_name") or "",
        "overview": overview or fallback_overview,
        "rating": round(float(detail_data.get("vote_average") or 0), 1),
        "vote_count": detail_data.get("vote_count", 0),
        "poster_url": f"https://image.tmdb.org/t/p/w500{poster_path}" if poster_path else None,
        "backdrop_url": f"https://image.tmdb.org/t/p/w1280{backdrop_path}" if backdrop_path else None,
        "genres": genres,
        "cast": cast,
        "release_date": release_date,
        "trailer_key": trailer_key,
        "trailer_url": build_youtube_trailer_url(title, year, trailer_key),
    }


async def fetch_tmdb_metadata(
    title: str,
    year: int | None,
    category: str,
    api_key: str,
    client: httpx.AsyncClient | None = None,
    language: str = DEFAULT_LANGUAGE,
) -> dict | None:
    """Busca metadados na API oficial do TMDB (The Movie Database) no idioma configurado."""
    if not api_key or not title:
        return None

    try:
        if client is not None:
            return await _fetch_tmdb_with_client(client, title, year, category, api_key, language=language)
        async with httpx.AsyncClient(timeout=8.0) as new_client:
            return await _fetch_tmdb_with_client(new_client, title, year, category, api_key, language=language)
    except Exception:
        return None


async def fetch_gemini_metadata(
    title: str,
    year: int | None,
    category: str,
    api_key: str,
    language: str = DEFAULT_LANGUAGE,
) -> dict | None:
    """Utiliza a API do Google Gemini para enriquecer sinopse, curiosidades e recomendações no idioma ativo."""
    if not api_key:
        return None

    lang = normalize_language(language)
    lang_label = SUPPORTED_LANGUAGES[lang]["llm_name"]

    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={api_key}"
        prompt = (
            f"You are a senior film curator for 'Jellyfin-refina'. "
            f"Analyze the following title: '{title}' ({year or 'year not specified'}), category: {category}. "
            f"MANDATORY: Write ALL text values strictly in {lang_label}. "
            "Provide a strict JSON response with this exact structure: "
            "{"
            f'"ai_synopsis": "Engaging synopsis written strictly in {lang_label}",'
            f'"trivia": ["Behind-the-scenes trivia 1 in {lang_label}", "Trivia 2", "Trivia 3"],'
            f'"why_watch": "Why this title is worth watching, written strictly in {lang_label}",'
            '"similar_titles": ["Title 1", "Title 2", "Title 3"]'
            "}"
        )

        payload = {
            "contents": [{
                "parts": [{"text": prompt}]
            }],
            "generationConfig": {
                "temperature": 0.4,
                "response_mime_type": "application/json"
            }
        }

        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code == 200:
                result = resp.json()
                candidates = result.get("candidates", [])
                if candidates:
                    content_text = candidates[0].get("content", {}).get("parts", [{}])[0].get("text", "")
                    return json.loads(content_text)
    except Exception:
        pass
    return None


def generate_local_fallback_metadata(item: MediaItem) -> dict:
    """Gera metadados locais elegantes caso nenhuma API externa esteja disponível."""
    size_mb = round(item.file_size_bytes / (1024 * 1024), 1) if item.file_size_bytes else 0
    category_labels = {
        "movie": "Filme",
        "series": "Série",
        "show": "Show / Concerto Musical"
    }
    cat_label = category_labels.get(item.category, "Vídeo")

    default_genres = {
        "movie": ["Cinema", "Acervo Local"],
        "series": ["Série de TV", "Episódios"],
        "show": ["Show Ao Vivo", "Música"]
    }.get(item.category, ["Geral"])

    return {
        "source": "local",
        "title": item.title,
        "overview": (
            f"{cat_label} catalogado localmente na biblioteca Jellyfin-refina. "
            f"Arquivo de vídeo com resolução {item.resolution}, tamanho de {size_mb} MB "
            f"e {'com legenda SRT detectada' if item.has_subtitles else 'sem legenda SRT encontrada'}."
        ),
        "rating": 7.5,
        "vote_count": 1,
        "poster_url": None,
        "backdrop_url": None,
        "genres": default_genres,
        "cast": [],
        "release_date": str(item.year) if item.year else "Ano desconhecido",
        "trailer_key": None,
        "trailer_url": build_youtube_trailer_url(item.title, item.year),
        "trivia": [
            f"Armazenado em: {item.file_path}",
            f"Formato detectado: {item.resolution} ({item.original_filename})",
            "Indexado automaticamente pelo scanner Jellyfin-refina."
        ],
        "why_watch": "Excelente título presente na sua coleção multimídia privada pronta para streaming."
    }


def _parse_metadata_json(raw_json: str | None) -> dict | None:
    if not raw_json:
        return None
    try:
        parsed = json.loads(raw_json)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def item_needs_tmdb_metadata(item: MediaItem) -> bool:
    """Indica se o item ainda não possui metadados/capa sincronizados pelo TMDB."""
    cached = _parse_metadata_json(item.metadata_json)
    if not cached:
        return True
    if cached.get("source") != "tmdb":
        return True
    if not cached.get("tmdb_id") and not cached.get("poster_url"):
        return True
    return False


def _merge_tmdb_with_existing(tmdb_meta: dict, existing_meta: dict | None, item: MediaItem) -> dict:
    """Combina novos metadados TMDB preservando enriquecimentos prévios do Gemini."""
    merged = dict(tmdb_meta)
    if not merged.get("trailer_url"):
        merged["trailer_url"] = build_youtube_trailer_url(item.title, item.year, merged.get("trailer_key"))

    if existing_meta:
        for field in GEMINI_FIELDS:
            if field in existing_meta and existing_meta[field] is not None:
                merged[field] = existing_meta[field]

    return merged


async def sync_missing_tmdb_metadata(force: bool = False, language: str | None = None) -> dict:
    """
    Tarefa em segundo plano para buscar em lote capas/pôsteres e metadados faltantes no TMDB.
    Utiliza sessão SQLite própria e cache em memória por título/categoria para evitar chamadas repetidas.
    """
    if tmdb_sync_lock.locked():
        return get_tmdb_sync_status()

    async with tmdb_sync_lock:
        db = SessionLocal()
        try:
            tmdb_key = get_api_key(db, "tmdb_api_key", ENV_TMDB_API)
            active_lang = normalize_language(language or get_language_from_db(db))
            now_iso = datetime.utcnow().isoformat()

            if not tmdb_key:
                tmdb_sync_status.update({
                    "running": False,
                    "total": 0,
                    "processed": 0,
                    "updated": 0,
                    "failed": 0,
                    "skipped": 0,
                    "current_title": None,
                    "started_at": now_iso,
                    "finished_at": now_iso,
                    "last_error": "TMDB API Key não configurada.",
                })
                return get_tmdb_sync_status()

            all_items = db.query(MediaItem).order_by(MediaItem.id.asc()).all()
            target_items = all_items if force else [it for it in all_items if item_needs_tmdb_metadata(it)]
            skipped_count = len(all_items) - len(target_items)

            tmdb_sync_status.update({
                "running": True,
                "total": len(target_items),
                "processed": 0,
                "updated": 0,
                "failed": 0,
                "skipped": skipped_count,
                "current_title": None,
                "started_at": now_iso,
                "finished_at": None,
                "last_error": None,
            })

            if not target_items:
                tmdb_sync_status["running"] = False
                tmdb_sync_status["finished_at"] = datetime.utcnow().isoformat()
                return get_tmdb_sync_status()

            lookup_cache: dict[tuple[str, str, int | None], dict | None] = {}

            async with httpx.AsyncClient(timeout=10.0) as client:
                for item in target_items:
                    tmdb_sync_status["current_title"] = item.title
                    cache_key = (item.category, (item.title or "").strip().lower(), item.year)

                    if cache_key in lookup_cache:
                        tmdb_meta = lookup_cache[cache_key]
                    else:
                        tmdb_meta = await fetch_tmdb_metadata(
                            item.title,
                            item.year,
                            item.category,
                            tmdb_key,
                            client=client,
                            language=active_lang,
                        )
                        lookup_cache[cache_key] = tmdb_meta
                        await asyncio.sleep(0.15)

                    if tmdb_meta:
                        existing_meta = _parse_metadata_json(item.metadata_json)
                        merged_meta = _merge_tmdb_with_existing(tmdb_meta, existing_meta, item)
                        item.metadata_json = json.dumps(merged_meta)
                        item.metadata_updated_at = datetime.utcnow()
                        db.commit()
                        tmdb_sync_status["updated"] += 1
                    else:
                        tmdb_sync_status["failed"] += 1

                    tmdb_sync_status["processed"] += 1

        except Exception as exc:
            db.rollback()
            logger.exception("Erro durante sincronização em lote do TMDB")
            tmdb_sync_status["last_error"] = str(exc)
        finally:
            tmdb_sync_status["running"] = False
            tmdb_sync_status["current_title"] = None
            tmdb_sync_status["finished_at"] = datetime.utcnow().isoformat()
            db.close()

    return get_tmdb_sync_status()


async def get_or_update_metadata(
    item: MediaItem,
    db: Session,
    force_refresh: bool = False,
    language: str | None = None,
) -> dict:
    """Obtém os metadados do cache do banco ou busca nas APIs externas com fallback inteligente."""
    tmdb_key = get_api_key(db, "tmdb_api_key", ENV_TMDB_API)
    gemini_key = get_api_key(db, "gemini_api_key", ENV_GEMINI_API)
    active_lang = normalize_language(language or get_language_from_db(db))

    cached = _parse_metadata_json(item.metadata_json)
    if not force_refresh and cached:
        cached_lang = cached.get("language")
        same_lang = (not cached_lang) or (cached_lang == active_lang)
        if (cached.get("source") == "tmdb" and same_lang) or not tmdb_key:
            return cached

    # 1. Tenta TMDB
    metadata = None
    if tmdb_key:
        metadata = await fetch_tmdb_metadata(
            item.title,
            item.year,
            item.category,
            tmdb_key,
            language=active_lang,
        )

    # 2. Se TMDB não retornou ou não está configurado, usa fallback local base
    if not metadata:
        metadata = generate_local_fallback_metadata(item)
    else:
        if not metadata.get("trailer_url"):
            metadata["trailer_url"] = build_youtube_trailer_url(item.title, item.year, metadata.get("trailer_key"))

    # 3. Enriquece com Google Gemini se configurado
    if gemini_key:
        ai_data = await fetch_gemini_metadata(
            item.title,
            item.year,
            item.category,
            gemini_key,
            language=active_lang,
        )
        if ai_data:
            metadata["gemini_enhanced"] = True
            if ai_data.get("ai_synopsis"):
                metadata["gemini_synopsis"] = ai_data["ai_synopsis"]
            if ai_data.get("trivia"):
                metadata["trivia"] = ai_data["trivia"]
            if ai_data.get("why_watch"):
                metadata["why_watch"] = ai_data["why_watch"]
            if ai_data.get("similar_titles"):
                metadata["similar_titles"] = ai_data["similar_titles"]

    # Salva em cache no SQLite
    try:
        item.metadata_json = json.dumps(metadata)
        item.metadata_updated_at = datetime.utcnow()
        db.commit()
    except Exception:
        db.rollback()

    return metadata

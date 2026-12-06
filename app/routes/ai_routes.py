import random
import json
import httpx
from fastapi import APIRouter, Depends, Request, Form
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import MediaItem
from app.auth import require_auth
from app.config import GEMINI_API_KEY as ENV_GEMINI_API
from app.i18n import SUPPORTED_LANGUAGES, get_current_language, get_moods, translate
from app.metadata_service import get_api_key, build_youtube_trailer_url
from app.templating import render_template

router = APIRouter()


@router.get("/recommendations", response_class=HTMLResponse)
@router.get("/recommend", response_class=HTMLResponse)
async def recommendations_page(
    request: Request,
    user=Depends(require_auth),
    db: Session = Depends(get_db),
):
    lang = get_current_language(request, db)
    moods = get_moods(lang)
    total_items = db.query(MediaItem).count()
    return render_template(request, "recommendations.html", {
        "user": user,
        "moods": moods,
        "total_items": total_items,
        "recommendation": None,
        "error": None,
    })


@router.post("/recommendations/ask", response_class=HTMLResponse)
@router.post("/recommend", response_class=HTMLResponse)
async def get_ai_recommendation(
    request: Request,
    mood_id: str = Form("fun"),
    category_filter: str = Form("all"),
    user=Depends(require_auth),
    db: Session = Depends(get_db),
):
    lang = get_current_language(request, db)
    moods = get_moods(lang)
    selected_mood = next((m for m in moods if m["id"] == mood_id), moods[0])
    target_lang_name = SUPPORTED_LANGUAGES[lang]["llm_name"]

    query = db.query(MediaItem)
    if category_filter in ["movie", "series", "show"]:
        query = query.filter(MediaItem.category == category_filter)

    available_items = query.all()
    if not available_items:
        return render_template(request, "recommendations.html", {
            "user": user,
            "moods": moods,
            "total_items": 0,
            "recommendation": None,
            "error": translate("rec.empty_error", lang),
        })

    gemini_key = get_api_key(db, "gemini_api_key", ENV_GEMINI_API)
    recommendation = None

    if gemini_key:
        try:
            catalog_sample = [
                {
                    "id": it.id,
                    "title": it.title,
                    "year": it.year,
                    "category": it.category,
                    "resolution": it.resolution,
                }
                for it in available_items[:40]
            ]

            prompt = (
                f"You are the intelligent curation assistant for 'Jellyfin-refina'. "
                f"The user's current mood is: '{selected_mood['name']}'. "
                f"Available local media library catalog: {json.dumps(catalog_sample, ensure_ascii=False)} "
                "Pick THE BEST matching title from this catalog for the requested mood. "
                f"MANDATORY: Write 'curator_verdict' strictly in {target_lang_name}. Do NOT use any other language. "
                "Respond strictly in JSON with this exact format: "
                "{"
                '"item_id": 123,'
                f'"curator_verdict": "Warm, enthusiastic explanation strictly in {target_lang_name} explaining why this title is the perfect pick right now",'
                '"match_score": 98'
                "}"
            )

            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={gemini_key}"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.5, "response_mime_type": "application/json"},
            }

            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(url, json=payload)
                if resp.status_code == 200:
                    resp_data = resp.json()
                    candidates = resp_data.get("candidates", [])
                    if candidates:
                        text = candidates[0].get("content", {}).get("parts", [{}])[0].get("text", "")
                        parsed = json.loads(text)
                        rec_id = parsed.get("item_id")
                        target_item = db.query(MediaItem).filter(MediaItem.id == rec_id).first()
                        if target_item:
                            recommendation = {
                                "item": target_item,
                                "verdict": parsed.get("curator_verdict") or translate("rec.default_verdict", lang),
                                "match_score": parsed.get("match_score", 95),
                                "engine": "Google Gemini IA",
                                "trailer_url": build_youtube_trailer_url(target_item.title, target_item.year),
                            }
        except Exception:
            recommendation = None

    if not recommendation:
        target_item = random.choice(available_items)
        recommendation = {
            "item": target_item,
            "verdict": translate(
                "rec.local_verdict",
                lang,
                title=target_item.title,
                mood=selected_mood["name"],
                resolution=target_item.resolution,
            ),
            "match_score": random.randint(88, 97),
            "engine": translate("rec.local_engine", lang),
            "trailer_url": build_youtube_trailer_url(target_item.title, target_item.year),
        }

    return render_template(request, "recommendations.html", {
        "user": user,
        "moods": moods,
        "total_items": len(available_items),
        "selected_mood_id": mood_id,
        "selected_category": category_filter,
        "recommendation": recommendation,
        "error": None,
    })

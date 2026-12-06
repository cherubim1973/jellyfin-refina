from fastapi import Request
from fastapi.templating import Jinja2Templates
from app.config import BASE_DIR
from app.i18n import (
    DEFAULT_LANGUAGE,
    SUPPORTED_LANGUAGES,
    get_current_language,
    translate,
)

templates_dir = BASE_DIR / "app" / "templates"
templates = Jinja2Templates(directory=str(templates_dir))
templates.env.globals["supported_languages"] = SUPPORTED_LANGUAGES
templates.env.globals["t"] = lambda key, **kw: translate(key, lang=DEFAULT_LANGUAGE, **kw)


def render_template(request: Request, name: str, context: dict | None = None, status_code: int = 200):
    """
    Renderiza um template Jinja2 injetando funções globais de i18n
    e garantindo compatibilidade estrita com Starlette/FastAPI.
    """
    ctx = context.copy() if context else {}
    lang = ctx.get("current_lang") or get_current_language(request)
    ctx["current_lang"] = lang
    ctx["lang_info"] = SUPPORTED_LANGUAGES.get(lang, SUPPORTED_LANGUAGES[DEFAULT_LANGUAGE])
    ctx["supported_languages"] = SUPPORTED_LANGUAGES
    ctx["t"] = lambda key, **kw: translate(key, lang=lang, **kw)

    return templates.TemplateResponse(
        request=request,
        name=name,
        context=ctx,
        status_code=status_code,
    )

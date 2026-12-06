import os
import re
import json
from datetime import datetime
from pathlib import Path
from sqlalchemy.orm import Session
from app.config import VIDEO_EXTENSIONS, SUBTITLE_EXTENSIONS
from app.models import MediaItem

# Tags técnicas / de release para higienização do título
UNAMBIGUOUS_CUT_TAGS = [
    r"\b(2160p|1080p|1080i|720p|576p|480p)\b",
    r"\b(bluray|blu-ray|bdrip|brrip|web-dl|webrip|hdtv|dvdrip|dvdr|remux|hdrip|hdcam|camrip)\b",
    r"\b(x264|x265|hevc|avc|h[\s\.]?264|h[\s\.]?265|xvid|divx|10bit|8bit)\b",
]
COMPILED_CUT_REGEX = re.compile("|".join(UNAMBIGUOUS_CUT_TAGS), re.IGNORECASE)

RELEASE_TAGS = [
    r"\b(2160p|1080p|1080i|720p|576p|480p|4k|uhd)\b",
    r"\b(bluray|blu-ray|bdrip|brrip|web-dl|webrip|hdtv|dvdrip|dvdr|remux|hdrip|hdcam|camrip)\b",
    r"\b(hdr10\+|hdr10plus|hdr10|hdr|dolby[\s\.-]?vision|dovi|dv)\b",
    r"\b(x264|x265|hevc|avc|h[\s\.]?264|h[\s\.]?265|xvid|divx|10bit|8bit)\b",
    r"\b(truehd|atmos|dts-hd[\s\.-]?ma|dts-hd|dts|ddp?[\s\.]?5[\s\.]?1|ddp?[\s\.]?2[\s\.]?0|ddp|ac3|aac|eac3|mp3|flac|lpcm|7[\s\.]?1|5[\s\.]?1|2[\s\.]?0)\b",
    r"\b(extended|remastered|unrated|directors[\s\.-]?cut|theatrical|criterion|proper|repack|dual[\s\.-]?[aá]udio|dual|multi|dublado|legendado|nacional|pt[\s\.-]?br)\b",
    r"\b(yify|rarbg|yts|flux|sparks|amiable|fgt|ettv|galaxyrg|cinefile|ntb|geckos|psa|evo|cmrg)\b",
    r"\[[^\]]*\]",  # Conteúdo entre colchetes [exemplo]
]
COMPILED_RELEASE_REGEX = re.compile("|".join(RELEASE_TAGS), re.IGNORECASE)

# Regex para ano entre parênteses/colchetes e ano isolado (1900 a 2099)
BRACKETED_YEAR_REGEX = re.compile(r"[\(\[]\s*(19\d{2}|20\d{2})\s*[\)\]]")
UNCLOSED_YEAR_REGEX = re.compile(r"[\(\[]\s*(19\d{2}|20\d{2})\b")
YEAR_REGEX = re.compile(r"\b(19\d{2}|20\d{2})\b")

# Regex para temporada e episódio em séries: S01E02, s1e2, 1x02, etc.
SERIES_EPISODE_REGEX = re.compile(
    r"(?:[sS](\d{1,2})[\s\.-]?[eE](\d{1,2})|(?<![a-zA-Z0-9])(\d{1,2})[xX](\d{1,2})(?![a-zA-Z0-9]))"
)

SEASON_FOLDER_REGEX = re.compile(
    r"^(?:season|temporada|temp|series|s|t)[\s\._-]*\d{1,2}$|^(?:extras?|specials?|featurettes?|subs?|subtitles?|legendas?|samples?)$",
    re.IGNORECASE,
)

SUBTITLE_DIR_NAMES = {"subs", "subtitles", "subtitle", "legendas", "legenda"}
SUBTITLE_LANG_TOKENS = {
    "pt", "pt-br", "pt_br", "ptbr", "por", "pob", "portuguese", "portugues",
    "en", "eng", "english", "es", "esp", "spa", "spanish",
    "fr", "fre", "fra", "de", "ger", "deu", "it", "ita", "ja", "jpn", "ko", "kor",
    "forced", "sdh", "cc", "hi", "default", "full",
}


def _is_valid_release_year(year: int) -> bool:
    """Valida se o número é um ano plausível de lançamento (evita 2049/2077 em títulos)."""
    max_year = datetime.utcnow().year + 1
    return 1900 <= year <= max_year


def _strip_unbalanced_brackets(text: str) -> str:
    """Remove parênteses e colchetes abertos/fechados sem par correspondente."""
    pairs = {"(": ")", "[": "]", "{": "}"}
    closers = {")": "(", "]": "[", "}": "{"}
    stack: list[tuple[str, int]] = []
    drop_indices: set[int] = set()

    for idx, ch in enumerate(text):
        if ch in pairs:
            stack.append((ch, idx))
        elif ch in closers:
            expected = closers[ch]
            if stack and stack[-1][0] == expected:
                stack.pop()
            else:
                drop_indices.add(idx)

    for _, idx in stack:
        drop_indices.add(idx)

    if not drop_indices:
        return text
    return "".join(ch for idx, ch in enumerate(text) if idx not in drop_indices)


def detect_resolution(filename: str) -> str:
    """Identifica a resolução a partir do nome do arquivo."""
    name_lower = filename.lower()
    if any(q in name_lower for q in ["2160p", "4k", "uhd"]):
        return "4K"
    if "1080p" in name_lower or "1080i" in name_lower:
        return "1080p"
    if "720p" in name_lower:
        return "720p"
    if "480p" in name_lower or "576p" in name_lower or "dvd" in name_lower:
        return "SD"
    return "1080p"


def clean_media_title(
    filename_without_ext: str,
    allow_empty_series: bool = False,
) -> tuple[str, int | None, int | None, int | None]:
    """
    Higieniza o nome do arquivo, removendo tags de qualidade/release, ano e parênteses residuais.
    Retorna (título_limpo, ano, temporada, episódio).
    """
    original = filename_without_ext or ""

    # Substitui pontos, underscores e '+' por espaços
    clean = re.sub(r"[\._\+]", " ", original)
    if " " not in clean and "-" in clean:
        clean = clean.replace("-", " ")

    # 1. Identifica temporada e episódio (se for série)
    season, episode = None, None
    series_match = SERIES_EPISODE_REGEX.search(clean)
    if series_match:
        if series_match.group(1) and series_match.group(2):
            season = int(series_match.group(1))
            episode = int(series_match.group(2))
        elif series_match.group(3) and series_match.group(4):
            season = int(series_match.group(3))
            episode = int(series_match.group(4))
        clean = clean[:series_match.start()]

    # 2. Identifica ano com prioridade para (AAAA) / [AAAA]
    year = None
    bracketed_matches = [
        m for m in BRACKETED_YEAR_REGEX.finditer(clean)
        if _is_valid_release_year(int(m.group(1)))
    ]
    if bracketed_matches:
        target_match = bracketed_matches[-1]
        year = int(target_match.group(1))
        before = clean[:target_match.start()].strip()
        if len(before) >= 2:
            clean = before
        else:
            clean = (clean[:target_match.start()] + " " + clean[target_match.end():]).strip()
    else:
        unclosed_matches = [
            m for m in UNCLOSED_YEAR_REGEX.finditer(clean)
            if _is_valid_release_year(int(m.group(1)))
        ]
        if unclosed_matches:
            target_match = unclosed_matches[-1]
            year = int(target_match.group(1))
            before = clean[:target_match.start()].strip()
            if len(before) >= 2:
                clean = before
            else:
                clean = (clean[:target_match.start()] + " " + clean[target_match.end():]).strip()
        else:
            standalone_matches = [
                m for m in YEAR_REGEX.finditer(clean)
                if _is_valid_release_year(int(m.group(1)))
            ]
            if standalone_matches:
                # Se houver mais de um ano (ex: "1917 2019 1080p"), usa o último
                target_match = standalone_matches[-1]
                before = clean[:target_match.start()].strip()
                if len(before) >= 2:
                    year = int(target_match.group(1))
                    clean = before

    # 3. Corta a partir da primeira tag técnica inequívoca (resolução/rip/codec), se houver título antes
    cut_match = COMPILED_CUT_REGEX.search(clean)
    if cut_match:
        before_cut = clean[:cut_match.start()].strip()
        if len(before_cut) >= 2:
            clean = before_cut

    # 4. Remove tags de release e conteúdo entre colchetes
    clean = COMPILED_RELEASE_REGEX.sub(" ", clean)

    # 5. Remove parênteses/colchetes vazios ou contendo apenas pontuação/espaços
    for _ in range(3):
        updated = re.sub(r"\([\s\-:,./]*\)|\[[\s\-:,./]*\]|\{[\s\-:,./]*\}", " ", clean)
        if updated == clean:
            break
        clean = updated

    # 6. Remove parênteses ou colchetes soltos/não fechados (ex: "Coraline (", "Cash Out (")
    clean = _strip_unbalanced_brackets(clean)

    # 7. Normaliza separadores e remove resíduos nas extremidades
    clean = re.sub(r"\s+-\s+", " - ", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    clean = re.sub(r"^[\s\-:,./|]+|[\s\-:,./|]+$", "", clean).strip()

    if season is not None and episode is not None and allow_empty_series and not clean:
        return "", year, season, episode

    if not clean or len(clean) < 1:
        fallback = re.sub(r"[\._\+]", " ", original)
        fallback = _strip_unbalanced_brackets(fallback)
        fallback = re.sub(r"\s+", " ", fallback).strip()
        fallback = re.sub(r"^[\s\-:,./|]+|[\s\-:,./|]+$", "", fallback).strip()
        clean = fallback or original

    return clean, year, season, episode


def _extract_series_metadata_from_path(
    file_path: Path,
    base_path: Path,
) -> tuple[str | None, int | None]:
    """Extrai nome e ano da série a partir da pasta pai quando o arquivo não traz o título."""
    try:
        base_resolved = base_path.resolve()
        current = file_path.parent.resolve()
    except Exception:
        base_resolved = base_path
        current = file_path.parent

    while current != base_resolved and current != current.parent:
        folder_name = current.name.strip()
        if folder_name and not SEASON_FOLDER_REGEX.match(folder_name):
            folder_title, folder_year, _, _ = clean_media_title(folder_name)
            if folder_title:
                return folder_title, folder_year
        current = current.parent

    return None, None


def _subtitle_matches_video(
    sub_path: Path,
    video_stem_lower: str,
    is_single_video_dir: bool,
    series_ep_tag: str | None,
) -> bool:
    """Verifica se um arquivo .srt pertence ao vídeo considerando sufixos de idioma."""
    sub_stem = sub_path.stem.lower()

    if sub_stem == video_stem_lower:
        return True

    if any(sub_stem.startswith(video_stem_lower + sep) for sep in (".", "_", "-", " ")):
        return True

    # Remove sufixos conhecidos de idioma (.pt-br, .por, .pt, .en, .forced, etc.) e compara
    tokens = re.split(r"[\._\s]+", sub_stem)
    while len(tokens) > 1 and tokens[-1] in SUBTITLE_LANG_TOKENS:
        tokens.pop()
        if ".".join(tokens) == video_stem_lower or " ".join(tokens) == video_stem_lower:
            return True

    if series_ep_tag and series_ep_tag in sub_stem:
        return True

    if is_single_video_dir:
        return True

    return False


def find_subtitles(video_file_path: Path) -> tuple[bool, list[str]]:
    """
    Verifica legendas .srt associadas ao vídeo, reconhecendo variações como
    .pt-BR.srt, .por.srt, .pt.srt, .en.srt e subpastas Subs/Subtitles/Legendas.
    Retorna (has_subtitles, lista_de_caminhos).
    """
    subtitle_paths: list[str] = []
    seen: set[str] = set()

    def _add_sub(path_obj: Path):
        path_str = str(path_obj)
        if path_str not in seen:
            seen.add(path_str)
            subtitle_paths.append(path_str)

    try:
        parent_dir = video_file_path.parent
        if not parent_dir.exists() or not parent_dir.is_dir():
            return False, []

        stem_lower = video_file_path.stem.lower()

        ep_match = SERIES_EPISODE_REGEX.search(stem_lower)
        series_ep_tag = None
        if ep_match and ep_match.group(1) and ep_match.group(2):
            series_ep_tag = f"s{int(ep_match.group(1)):02d}e{int(ep_match.group(2)):02d}"

        entries = list(parent_dir.iterdir())
        video_count = sum(
            1 for entry in entries
            if entry.is_file() and entry.suffix.lower() in VIDEO_EXTENSIONS
        )
        is_single_video_dir = video_count <= 1

        # 1. Legendas na mesma pasta do vídeo
        for item in entries:
            if item.is_file() and item.suffix.lower() in SUBTITLE_EXTENSIONS:
                if _subtitle_matches_video(item, stem_lower, is_single_video_dir, series_ep_tag):
                    _add_sub(item)

        # 2. Subpastas comuns de legendas (Subs, Subtitles, Legendas)
        for entry in entries:
            if entry.is_dir() and entry.name.lower() in SUBTITLE_DIR_NAMES:
                for sub_item in entry.iterdir():
                    if sub_item.is_file() and sub_item.suffix.lower() in SUBTITLE_EXTENSIONS:
                        if _subtitle_matches_video(sub_item, stem_lower, is_single_video_dir, series_ep_tag):
                            _add_sub(sub_item)
                    elif sub_item.is_dir() and (
                        sub_item.name.lower() == stem_lower
                        or (series_ep_tag and series_ep_tag in sub_item.name.lower())
                        or is_single_video_dir
                    ):
                        for nested_sub in sub_item.iterdir():
                            if nested_sub.is_file() and nested_sub.suffix.lower() in SUBTITLE_EXTENSIONS:
                                _add_sub(nested_sub)
    except Exception:
        pass

    subtitle_paths.sort()
    return len(subtitle_paths) > 0, subtitle_paths


def scan_directory(category: str, base_path_str: str, db: Session) -> dict:
    """
    Varre recursivamente um diretório de mídia, atualiza o banco de dados SQLite
    e remove registros órfãos cujo file_path não exista mais no disco.
    """
    result = {
        "category": category,
        "path": base_path_str,
        "scanned_files": 0,
        "added_items": 0,
        "updated_items": 0,
        "removed_items": 0,
        "errors": [],
    }

    if not base_path_str or not os.path.exists(base_path_str):
        result["errors"].append(f"Diretório não encontrado: {base_path_str}")
        return result

    base_path = Path(base_path_str)

    try:
        for root, _, files in os.walk(base_path):
            for file_name in files:
                file_path = Path(root) / file_name
                file_ext = file_path.suffix.lower()

                if file_ext in VIDEO_EXTENSIONS:
                    result["scanned_files"] += 1
                    try:
                        file_size = file_path.stat().st_size
                        stem = file_path.stem
                        clean_title, year, season, episode = clean_media_title(
                            stem,
                            allow_empty_series=(category == "series"),
                        )

                        if category == "series":
                            folder_title, folder_year = _extract_series_metadata_from_path(file_path, base_path)
                            if not clean_title and folder_title:
                                clean_title = folder_title
                            if not clean_title:
                                clean_title, _, _, _ = clean_media_title(stem, allow_empty_series=False)
                            if year is None and folder_year is not None:
                                year = folder_year

                        resolution = detect_resolution(file_name)
                        has_subtitles, subtitle_paths = find_subtitles(file_path)

                        existing = db.query(MediaItem).filter(MediaItem.file_path == str(file_path)).first()

                        if existing:
                            existing.category = category
                            existing.title = clean_title
                            existing.original_filename = file_name
                            existing.file_size_bytes = file_size
                            existing.resolution = resolution
                            existing.year = year or existing.year
                            existing.season = season
                            existing.episode = episode
                            existing.has_subtitles = has_subtitles
                            existing.subtitle_paths = json.dumps(subtitle_paths)
                            result["updated_items"] += 1
                        else:
                            new_item = MediaItem(
                                category=category,
                                title=clean_title,
                                original_filename=file_name,
                                file_path=str(file_path),
                                file_size_bytes=file_size,
                                resolution=resolution,
                                year=year,
                                season=season,
                                episode=episode,
                                has_subtitles=has_subtitles,
                                subtitle_paths=json.dumps(subtitle_paths),
                                metadata_json=None,
                            )
                            db.add(new_item)
                            result["added_items"] += 1
                    except Exception as e:
                        result["errors"].append(f"Erro ao processar {file_name}: {str(e)}")

        # Limpeza de registros órfãos: remove itens da categoria cujo arquivo não existe mais no disco
        existing_category_items = db.query(MediaItem).filter(MediaItem.category == category).all()
        for db_item in existing_category_items:
            if not db_item.file_path or not os.path.isfile(db_item.file_path):
                db.delete(db_item)
                result["removed_items"] += 1

        db.commit()
    except Exception as e:
        db.rollback()
        result["errors"].append(f"Erro geral durante varredura: {str(e)}")

    return result

"""Show the "why it was suggested" rationale in the reader's language.

The rationale is written once, in English, by the recommender LLM and stored
on the request.  Like titles and overviews (see services/tmdb/localization.py),
it is translated at display time only: listing routes pass their items through
:func:`translate_rationales`, which swaps in a cached translation and asks the
LLM for the missing ones, once per distinct text and language.

Only what is shown changes.  The stored rationale, the payloads sent to Seer
and the text the recommender sees keep the original English.

Translations happen on the request path, so they get a small overall budget:
what the LLM has not answered by then is skipped, the original text is shown,
and the translation is tried again on the next request.  Any failure — no LLM
configured, timeout, error — leaves the original text untouched.
"""
import asyncio
import hashlib
from typing import Dict, Iterable, Optional

from api_service.config.logger_manager import LoggerManager
from api_service.services.llm.llm_service import get_llm_client, llm_runtime_config, message_text
from api_service.services.tmdb.localization import needs_translation
from api_service.utils.asyncio_loop import run_coroutine_sync

logger = LoggerManager.get_logger("RationaleTranslation")

# A failure is retried on every request that shows the text, so each distinct
# failure is logged at WARNING once per process and at DEBUG afterwards:
# visible in the default INFO logs without spamming them on every list view.
_warned_failures: set = set()


def _log_failure(key: str, message: str, *args) -> None:
    """Log a translation failure at WARNING the first time, at DEBUG after that."""
    if key in _warned_failures:
        logger.debug(message, *args)
        return
    _warned_failures.add(key)
    logger.warning(message, *args)

# For all missing translations of one list request together, not per call
# (mirrors localization.LOOKUP_BUDGET_SECONDS).
TRANSLATION_BUDGET_SECONDS = 3.0
# A single LLM call never waits longer than this; recommendation jobs get 120s,
# but this runs on the request path of a list view.
PER_CALL_TIMEOUT_SECONDS = 10
_MAX_PARALLEL = 4

_SYSTEM_MESSAGE = "You are a translator. Output only the translation, nothing else."

# TMDb language code -> English language name for the prompt.  Codes not
# listed here fall back to their base language, then to the raw code.
_LANGUAGE_NAMES = {
    'fr': 'French',
    'de': 'German',
    'es': 'Spanish',
    'it': 'Italian',
    'pt': 'Portuguese',
    'pt-BR': 'Brazilian Portuguese',
    'nl': 'Dutch',
    'pl': 'Polish',
    'ru': 'Russian',
    'ja': 'Japanese',
    'ko': 'Korean',
    'zh': 'Chinese',
    'sv': 'Swedish',
    'da': 'Danish',
    'fi': 'Finnish',
    'no': 'Norwegian',
    'tr': 'Turkish',
    'ar': 'Arabic',
    'hi': 'Hindi',
}


def rationale_hash(text: str) -> str:
    """The cache key of a rationale text: the sha256 hex digest of the original."""
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def language_name(language: str) -> str:
    """The English name of a TMDb language code, for the translation prompt."""
    return (_LANGUAGE_NAMES.get(language)
            or _LANGUAGE_NAMES.get(language.split('-')[0])
            or language)


def _prompt(text: str, language: str) -> list:
    """The messages asking for one translation: short, same meaning, nothing else."""
    return [
        {"role": "system", "content": _SYSTEM_MESSAGE},
        {"role": "user", "content": (
            f'Translate the following sentence to {language_name(language)}: "{text}"\n'
            "Keep it short — a single sentence with the same meaning — and output only the translation."
        )},
    ]


async def _translate_one(client, model: str, semaphore: asyncio.Semaphore,
                         text: str, language: str) -> Optional[str]:
    async with semaphore:
        try:
            response = await client.chat.completions.create(
                model=model,
                messages=_prompt(text, language),
            )
        except Exception as exc:
            _log_failure(f"call:{language}:{type(exc).__name__}",
                         "Rationale translation to '%s' failed (%s): %s. "
                         "The original text is kept and retried on the next request.",
                         language, type(exc).__name__, exc)
            return None
    choices = getattr(response, 'choices', None) or []
    translated = message_text(choices[0].message.content if choices else None).strip()
    return translated or None


async def fetch_rationale_translations(texts: Iterable[str], language: str,
                                       budget: float = TRANSLATION_BUDGET_SECONDS) -> Dict[str, str]:
    """
    Translate rationale texts with the LLM within one time budget.

    Args:
        texts: Original (English) rationale texts to translate.
        language: TMDb language code to translate into.
        budget: Seconds for all calls together.  Calls still running then are
            cancelled and left out of the result.

    Returns:
        dict: {original text: translation} for the calls that succeeded in
        time; failed, cancelled and skipped ones are left out.  Empty when no
        LLM is configured.
    """
    texts = list(dict.fromkeys(text for text in texts if isinstance(text, str) and text.strip()))
    if not texts:
        return {}
    # The shared provider, like the shared TMDb key title localization uses.
    config = llm_runtime_config()
    client = get_llm_client(config=config, timeout=PER_CALL_TIMEOUT_SECONDS)
    if not client:
        _log_failure(f"no-client:{language}",
                     "LLM not configured; rationales stay in their original language "
                     "(reader language '%s').", language)
        return {}
    model = config.get("LLM_MODEL", "gpt-4o-mini")
    semaphore = asyncio.Semaphore(_MAX_PARALLEL)
    tasks = [asyncio.ensure_future(_translate_one(client, model, semaphore, text, language))
             for text in texts]
    try:
        done, pending = await asyncio.wait(tasks, timeout=budget)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
            _log_failure(f"budget:{language}",
                         "Rationale translation budget of %ss used up for '%s'; %d of %d "
                         "left for the next request.", budget, language, len(pending), len(tasks))
        return {text: task.result() for text, task in zip(texts, tasks)
                if task in done and task.exception() is None and task.result()}
    finally:
        try:
            await client.close()
        except Exception as exc:
            logger.debug("Ignoring LLM client close failure: %s", exc)


def _translations_for(db, texts: list, language: str, run) -> Dict[str, str]:
    """
    Cached translations for the texts, translating and storing missing ones.

    A translation that fails is not stored, so it is tried again next time.
    Returns {rationale_hash: translated text}.
    """
    found = db.get_rationale_translations([rationale_hash(text) for text in texts], language)
    missing = [text for text in texts if rationale_hash(text) not in found]
    if missing:
        fetched = run(fetch_rationale_translations(missing, language, budget=TRANSLATION_BUDGET_SECONDS))
        for text, translated in fetched.items():
            try:
                db.save_rationale_translation(rationale_hash(text), language, translated)
            except Exception as exc:  # a full cache must not break a list
                logger.warning("Could not cache rationale translation: %s", exc)
        found.update({rationale_hash(text): translated for text, translated in fetched.items()})
    return found


def translate_rationales(items: list, language: str, db,
                         run=run_coroutine_sync) -> list:
    """
    Replace item['rationale'] with its translation, in place.

    Args:
        items: dicts to change; items without a rationale are left alone.
        language: the reader's TMDb display language code.
        db: Database manager with the rationale_translations cache.
        run: Runs a coroutine synchronously.

    Returns:
        items, for chaining.  On any failure the original texts are kept.
    """
    if not items or not needs_translation(language):
        return items
    texts = [item.get('rationale') for item in items
             if isinstance(item.get('rationale'), str) and item.get('rationale').strip()]
    if not texts:
        return items
    try:
        found = _translations_for(db, texts, language, run)
    except Exception as exc:
        # Showing the original language is always better than showing nothing.
        _log_failure(f"cache:{language}", "Rationale translation skipped for '%s': %s", language, exc)
        return items
    for item in items:
        original = item.get('rationale')
        if not isinstance(original, str) or not original.strip():
            continue
        translated = found.get(rationale_hash(original))
        if translated:
            item['rationale'] = translated
    return items

"""Canonical request-source tags for non-TMDb automation origins."""

DISCOVER_SOURCE = "discover"
TRAKT_RECOMMENDATIONS_SOURCE = "trakt_recommendations"
AI_SEARCH_SOURCE = "ai_search"

REQUEST_SOURCE_LABELS = {
    'list_import': 'Import list',
    DISCOVER_SOURCE: "Discover",
    TRAKT_RECOMMENDATIONS_SOURCE: "Trakt Recommendations",
}

# Shown when no watched item could be attributed to the recommendation.
LLM_RECOMMENDATION_LABEL = "LLM Recommendation"

AI_SEARCH_LABEL = "AI Search"

# Shown when a source id was recorded but resolves to neither cached metadata
# nor a canonical tag.
UNKNOWN_SOURCE_LABEL = "Unknown Source"


def is_tmdb_metadata_source_id(source_id) -> bool:
    """Return True when *source_id* should be stored in the metadata table."""
    if source_id is None:
        return False
    text = str(source_id)
    if text in REQUEST_SOURCE_LABELS or text == AI_SEARCH_SOURCE:
        return False
    return text.isdigit()


def resolve_request_source_label(source_id, metadata_title=None):
    """Resolve a payload-stored source id to its display label.

    Python counterpart of :func:`request_source_title_sql` for call sites that
    cannot resolve the label in SQL (e.g. sources stored inside a JSON payload).
    Both map a cached metadata title first, then the canonical tags, then
    ``ai_search``, then ``0``; a recorded id that resolves to none of those is
    ``UNKNOWN_SOURCE_LABEL`` in both.  They deliberately differ on a missing
    id: the SQL labels source-less *requests-table* rows as Discover (their
    historical meaning), while a payload with no recorded source returns None
    here so the caller falls back to its own context instead of inventing one.

    :param source_id: Raw ``_source_id`` from the payload: a TMDb id, a
        canonical source tag (``discover``, ``trakt_recommendations``,
        ``list_import``, ``ai_search``), ``0`` or None.
    :param metadata_title: Title looked up in the metadata table for a TMDb
        source id, when available.
    :return: Human-readable source label, or None when no source was recorded.
    """
    if source_id is None or str(source_id) == '':
        return None
    if metadata_title:
        return metadata_title
    text = str(source_id)
    if text in REQUEST_SOURCE_LABELS:
        return REQUEST_SOURCE_LABELS[text]
    if text == AI_SEARCH_SOURCE:
        return AI_SEARCH_LABEL
    if text == '0':
        return LLM_RECOMMENDATION_LABEL
    return UNKNOWN_SOURCE_LABEL


def request_source_title_sql(source_alias: str = "r") -> str:
    """Build a SQL CASE expression for grouped request source titles."""
    when_clauses = "\n                ".join(
        f"WHEN {source_alias}.tmdb_source_id = '{tag}' THEN '{label}'"
        for tag, label in REQUEST_SOURCE_LABELS.items()
    )
    return f"""CASE
                WHEN s.title IS NOT NULL THEN s.title
                {when_clauses}
                WHEN {source_alias}.tmdb_source_id = '0' THEN '{LLM_RECOMMENDATION_LABEL}'
                WHEN {source_alias}.tmdb_source_id IS NULL OR {source_alias}.tmdb_source_id = '' THEN 'Discover'
                ELSE '{UNKNOWN_SOURCE_LABEL}'
            END"""


def request_source_id_sql(source_alias: str = "r", metadata_alias: str = "s") -> str:
    """Build a stable source id, mapping legacy source-less Discover rows correctly."""
    return (
        f"COALESCE({metadata_alias}.media_id, "
        f"NULLIF({source_alias}.tmdb_source_id, ''), '{DISCOVER_SOURCE}')"
    )

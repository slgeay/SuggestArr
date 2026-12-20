"""Reset of generated suggestions and results.

Only data SuggestArr derived from watch history is deleted here: held
suggestions, the history of requests sent to Seer, job run history, season
follow-up state, rating prompt delivery state, suggestion feedback, AI Search
memory and stale submission locks. Configuration, job definitions, users, API
keys, integrations, watch history, the suggestion blacklist and the cleanup
audit log are never touched.
"""

from api_service.exceptions.database_exceptions import DatabaseError

# Tables holding generated data, in deletion order (children before parents:
# request_replacements references pending_requests.id and would orphan
# otherwise). submission_locks is deleted last and only for stale rows, so an
# in-flight submit lock is never dropped.
RESET_TABLES = (
    'request_replacements',
    'season_followups',
    'season_followup_scans',
    'rating_prompts',
    'suggestion_feedback',
    'pending_requests',
    'job_execution_history',
    'unwatched_suggestion_cycles',
    'requests',
    'ai_search_seen',
    'ai_search_feedback',
    'submission_locks',
)

# Tables that are never deleted by the reset. Kept explicit so that a schema
# change adding a table fails the guard test until it is classified.
KEEP_TABLES = frozenset({
    'auth_users',
    'refresh_tokens',
    'user_media_profiles',
    'users',
    'api_keys',
    'integrations',
    'discover_jobs',
    'list_import_runs',
    'cleanup_settings',
    'suggestion_blacklist',
    'media_user_identities',
    'trakt_account_links',
    'trakt_oauth_tokens',
    'trakt_sources',
    'simkl_account_links',
    'simkl_oauth_tokens',
    'simkl_sources',
    'floppy_account_links',
    'watched_media',
    'ai_search_history',
    'recap_preferences',
    'recap_prompts',
    'recap_titles',
    'cleanup_log',
    'request_expiry_log',
    'webhook_deliveries',
    'metadata',
    'metadata_translations',
    # Derived display data, like metadata_translations: a cache of translations
    # shown per reader, not generated suggestions.
    'rationale_translations',
    'media_availability',
    'simkl_watched_cache',
    'job_list_state',
})

# Locks older than this are crash leftovers; younger locks belong to an
# in-flight submit and are kept. Matches purge_stale_submission_locks.
STALE_LOCK_TTL_SECONDS = 3600


class ResetMixin:
    def _stale_submission_lock_delete(self):
        """Build the stale-lock DELETE for the configured database engine.

        Reuses the three-engine timestamp arithmetic of
        RequestQueueMixin.purge_stale_submission_locks so a lock held by an
        in-flight submit is never dropped.

        :return: Tuple of (query, params).
        """
        if self.db_type == 'sqlite':
            return (
                "DELETE FROM submission_locks WHERE locked_at < datetime('now', '-' || ? || ' seconds')",
                (str(STALE_LOCK_TTL_SECONDS),),
            )
        if self.db_type == 'postgres':
            return (
                "DELETE FROM submission_locks WHERE locked_at < NOW() - (INTERVAL '1 second' * %s)",
                (STALE_LOCK_TTL_SECONDS,),
            )
        # mysql / mariadb
        return (
            "DELETE FROM submission_locks WHERE locked_at < DATE_SUB(NOW(), INTERVAL %s SECOND)",
            (STALE_LOCK_TTL_SECONDS,),
        )

    def _reset_statements(self):
        """Yield (table, query, params) for every reset table, in deletion order."""
        for table in RESET_TABLES:
            if table == 'submission_locks':
                query, params = self._stale_submission_lock_delete()
                yield table, query, params
            else:
                yield table, f"DELETE FROM {table}", ()

    def reset_suggestions_and_results(self) -> dict:
        """Delete generated suggestions and results in a single transaction.

        Every table of RESET_TABLES is cleared in order, except
        submission_locks where only stale rows are removed. Nothing outside
        RESET_TABLES is touched.

        :return: Mapping of table name to the number of deleted rows.
        :raises DatabaseError: When the deletion fails, after rolling back.
        """
        deleted = {}
        try:
            with self.get_connection() as conn:
                try:
                    cursor = conn.cursor()
                    for table, query, params in self._reset_statements():
                        cursor.execute(query, params)
                        deleted[table] = max(cursor.rowcount or 0, 0)
                    conn.commit()
                except Exception:
                    # Explicit rollback: get_connection only rolls back on its
                    # own for non-sqlite engines.
                    conn.rollback()
                    raise
        except Exception as exc:
            self.logger.error("Failed to reset suggestions and results: %s", exc)
            raise DatabaseError("Failed to reset suggestions and results") from exc
        self.logger.info("Reset suggestions and results: %s", deleted)
        return deleted

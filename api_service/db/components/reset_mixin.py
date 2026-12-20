"""Reset of generated suggestions and results.

Only data SuggestArr derived from watch history is deleted here: held
suggestions, the history of requests sent to Seer, job run history and AI
Search memory. Configuration, job definitions, users, API keys, integrations,
cleanup settings/logs and the suggestion blacklist are never touched.
"""

from api_service.exceptions.database_exceptions import DatabaseError

# Tables holding generated data, mapped to the key reported back to the caller.
RESULT_TABLES = (
    ('pending_requests', 'suggestions'),
    ('requests', 'requests'),
    ('job_execution_history', 'job_runs'),
    ('unwatched_suggestion_cycles', 'pause_cycles'),
    ('ai_search_seen', 'ai_search_seen'),
    ('ai_search_feedback', 'ai_search_feedback'),
    ('submission_locks', 'submission_locks'),
)


class ResetMixin:
    def reset_suggestions_and_results(self) -> dict:
        """Delete generated suggestions and results in a single transaction.

        :return: Mapping of result key to the number of deleted rows.
        :raises DatabaseError: When the deletion fails, after rolling back.
        """
        deleted = {}
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                for table, key in RESULT_TABLES:
                    cursor.execute(f"DELETE FROM {table}")
                    deleted[key] = max(cursor.rowcount or 0, 0)
                conn.commit()
        except Exception as exc:
            self.logger.error("Failed to reset suggestions and results: %s", exc)
            raise DatabaseError("Failed to reset suggestions and results") from exc
        self.logger.info("Reset suggestions and results: %s", deleted)
        return deleted

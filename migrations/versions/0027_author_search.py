"""Index current and historical author artifact text for scoped substring queries."""

from alembic import op

revision = "0027_author_search"
down_revision = "0026_library_settings"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("""
        CREATE FUNCTION nf_author_search_text(doc jsonb) RETURNS text
        LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
            SELECT (
                COALESCE(doc #>> '{fields,placement,title}', '') || chr(10) ||
                COALESCE((SELECT string_agg(value #>> '{}', chr(10) ORDER BY key)
                          FROM jsonb_each(doc->'fields') WHERE jsonb_typeof(value) = 'string'), '') || chr(10) ||
                COALESCE((SELECT string_agg(note->>'message', chr(10) ORDER BY position)
                          FROM jsonb_array_elements(doc->'annotations') WITH ORDINALITY AS a(note, position)), '')
            )
        $$
    """)
    op.execute("""
        CREATE INDEX ix_artifact_author_search
        ON nf_artifacts USING gin (lower(nf_author_search_text(payload)) gin_trgm_ops)
        WHERE kind IN ('AUTHOR_SCENE_DRAFT', 'AUTHOR_WORLD_DRAFT')
    """)


def downgrade():
    op.execute("DROP INDEX ix_artifact_author_search")
    op.execute("DROP FUNCTION nf_author_search_text(jsonb)")

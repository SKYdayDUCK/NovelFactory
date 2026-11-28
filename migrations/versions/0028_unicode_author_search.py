"""Make indexed author-draft search independent of database locale."""

from alembic import op

revision = "0028_unicode_author_search"
down_revision = "0027_author_search"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION nf_author_search_grams(value text) RETURNS text[]
        LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
            WITH characters AS (
                SELECT character, lead(character) OVER ordered AS second,
                       lead(character, 2) OVER ordered AS third
                FROM unnest(string_to_array(value, NULL)) WITH ORDINALITY AS input(character, position)
                WINDOW ordered AS (ORDER BY position)
            )
            SELECT ARRAY(
                SELECT DISTINCT character || second || third
                FROM characters WHERE third IS NOT NULL
            )
        $$
    """)
    op.execute("""
        CREATE INDEX ix_artifact_author_unicode_search
        ON nf_artifacts USING gin (nf_author_search_grams(lower(nf_author_search_text(payload))))
        WHERE kind IN ('AUTHOR_SCENE_DRAFT', 'AUTHOR_WORLD_DRAFT')
    """)
    op.execute("DROP INDEX ix_artifact_author_search")


def downgrade():
    op.execute("""
        CREATE INDEX ix_artifact_author_search
        ON nf_artifacts USING gin (lower(nf_author_search_text(payload)) gin_trgm_ops)
        WHERE kind IN ('AUTHOR_SCENE_DRAFT', 'AUTHOR_WORLD_DRAFT')
    """)
    op.execute("DROP INDEX ix_artifact_author_unicode_search")
    op.execute("DROP FUNCTION nf_author_search_grams(text)")

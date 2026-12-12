CREATE EXTENSION IF NOT EXISTS pg_search;
CREATE SCHEMA IF NOT EXISTS paper_search;

CREATE TABLE IF NOT EXISTS paper_search.documents (
    id bigint PRIMARY KEY,
    title text NOT NULL,
    abstract text NOT NULL,
    search_vector tsvector GENERATED ALWAYS AS (
        to_tsvector('english', title || ' ' || abstract)
    ) STORED
);

CREATE INDEX IF NOT EXISTS documents_postgres_search
    ON paper_search.documents USING gin (search_vector);

CREATE INDEX IF NOT EXISTS documents_paradedb_search ON paper_search.documents
    USING paradedb (
        id,
        (title::pdb.simple('stemmer=english', 'stopwords_language=english')),
        (abstract::pdb.simple('stemmer=english', 'stopwords_language=english'))
    );

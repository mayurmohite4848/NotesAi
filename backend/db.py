import os
import re
import sqlite3
import json
from datetime import datetime, timezone

_UNSET = object()


def get_default_db_path():
    return os.environ.get(
        "DATABASE_PATH",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "notes.db")
    )


def _resolve_db_target(db_path=None):
    """
    Determines whether to use PostgreSQL (Supabase) or SQLite.
    Explicit local file db_path (used in unit tests) always selects SQLite.
    """
    if db_path is not None:
        if str(db_path).startswith(("postgres://", "postgresql://")):
            return ("postgres", db_path)
        return ("sqlite", db_path)

    try:
        from flask import current_app
        cfg_url = (current_app.config.get("DATABASE_URL") or "").strip()
        if cfg_url.startswith(("postgres://", "postgresql://")):
            return ("postgres", cfg_url)
        if current_app.config.get("TESTING") and current_app.config.get("DATABASE_PATH"):
            return ("sqlite", current_app.config["DATABASE_PATH"])
    except Exception:
        pass

    env_url = (os.environ.get("DATABASE_URL") or "").strip()
    if env_url.startswith(("postgres://", "postgresql://")):
        return ("postgres", env_url)

    try:
        from flask import current_app
        cfg_path = current_app.config.get("DATABASE_PATH")
        if cfg_path:
            return ("sqlite", cfg_path)
    except Exception:
        pass

    return ("sqlite", get_default_db_path())


def is_postgres_active(db_path=None):
    engine, _ = _resolve_db_target(db_path)
    return engine == "postgres"


def _translate_sql_for_postgres(sql):
    """
    Converts SQLite-style '?' placeholders outside single-quoted literals to '%s'
    and 'LIKE' to 'ILIKE' for case-insensitive matching in PostgreSQL.
    """
    out = []
    in_quote = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_quote and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_quote = not in_quote
        elif ch == "?" and not in_quote:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    translated = "".join(out)
    translated = re.sub(r"\bLIKE\b", "ILIKE", translated)
    return translated


class _PostgresCursorWrapper:
    """Wraps psycopg2 RealDictCursor so .lastrowid and '?' placeholders match sqlite3."""

    def __init__(self, cursor):
        self._cursor = cursor
        self.lastrowid = None

    @property
    def rowcount(self):
        return self._cursor.rowcount

    def execute(self, sql, params=None):
        pg_sql = _translate_sql_for_postgres(sql).strip()
        is_insert = pg_sql.lstrip().upper().startswith("INSERT ")
        has_returning = bool(re.search(r"\bRETURNING\b", pg_sql, re.IGNORECASE))

        if is_insert and not has_returning:
            pg_sql = pg_sql.rstrip(";") + " RETURNING id"

        if params is None:
            self._cursor.execute(pg_sql)
        else:
            self._cursor.execute(pg_sql, tuple(params) if not isinstance(params, tuple) else params)

        if is_insert and not has_returning:
            row = self._cursor.fetchone()
            if row:
                self.lastrowid = row["id"] if isinstance(row, dict) else row[0]
        return self

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()


class _PostgresConnectionWrapper:
    """Wraps a psycopg2 connection with sqlite3-compatible cursor/commit/close methods."""

    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        from psycopg2.extras import RealDictCursor
        return _PostgresCursorWrapper(self._conn.cursor(cursor_factory=RealDictCursor))

    def execute(self, sql, params=None):
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def get_db_connection(db_path=None):
    """Establishes and returns a SQLite or PostgreSQL (Supabase) database connection."""
    engine, target = _resolve_db_target(db_path)

    if engine == "postgres":
        import psycopg2
        conn_url = target
        if "sslmode=" not in conn_url:
            sep = "&" if "?" in conn_url else "?"
            conn_url = f"{conn_url}{sep}sslmode=require"
        pg_conn = psycopg2.connect(conn_url, connect_timeout=10)
        return _PostgresConnectionWrapper(pg_conn)

    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _now_ts(db_path=None):
    if is_postgres_active(db_path):
        return datetime.now(timezone.utc)
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _serialize_dt(val):
    if isinstance(val, datetime):
        return val.isoformat()
    return val


def _parse_json_field(val, default=None):
    if val is None:
        return default
    if isinstance(val, (dict, list)):
        return val
    if isinstance(val, str):
        try:
            return json.loads(val)
        except Exception:
            return default if default is not None else val
    return val


def _build_read_scope(user_id, alias="", include_demo=True):
    """
    Returns (sql_fragment, params) for multi-tenant SELECT isolation.
    Signed-in users see their own items (and demo items if include_demo=True).
    Guests (user_id is None) see guest items (user_id IS NULL) and demo items.
    """
    prefix = f"{alias}." if alias else ""
    if user_id:
        if include_demo:
            return f"({prefix}user_id = ? OR {prefix}is_demo = TRUE)", [str(user_id)]
        return f"{prefix}user_id = ?", [str(user_id)]
    if include_demo:
        return f"({prefix}user_id IS NULL OR {prefix}is_demo = TRUE)", []
    return f"{prefix}user_id IS NULL", []


def _can_read_row(row_dict, user_id):
    if not row_dict:
        return False
    if row_dict.get("is_demo"):
        return True
    owner = row_dict.get("user_id")
    owner_str = str(owner) if owner is not None else None
    if user_id:
        return owner_str == str(user_id)
    return owner_str is None


def _can_mutate_row(row_dict, user_id):
    if not row_dict:
        return False
    owner = row_dict.get("user_id")
    owner_str = str(owner) if owner is not None else None
    if user_id:
        return owner_str == str(user_id)
    return owner_str is None


def _init_postgres_schema(conn):
    cursor = conn.cursor()
    statements = [
        """
        CREATE TABLE IF NOT EXISTS public.notebooks (
            id BIGSERIAL PRIMARY KEY,
            user_id UUID,
            title TEXT NOT NULL,
            description TEXT,
            subject_tag TEXT DEFAULT 'General',
            cover_color TEXT DEFAULT '#6366f1',
            cover_image TEXT,
            is_favorite BOOLEAN DEFAULT FALSE,
            is_demo BOOLEAN DEFAULT FALSE,
            created_at TIMESTAMPTZ DEFAULT timezone('utc'::text, now()) NOT NULL,
            updated_at TIMESTAMPTZ DEFAULT timezone('utc'::text, now()) NOT NULL
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS public.notebook_pages (
            id BIGSERIAL PRIMARY KEY,
            notebook_id BIGINT REFERENCES public.notebooks(id) ON DELETE CASCADE NOT NULL,
            user_id UUID,
            page_number INTEGER DEFAULT 1 NOT NULL,
            title TEXT,
            content TEXT NOT NULL,
            extracted_text TEXT,
            image_filename TEXT,
            image_path TEXT,
            cleaned_image_path TEXT,
            image_metadata JSONB,
            ai_summary JSONB,
            created_at TIMESTAMPTZ DEFAULT timezone('utc'::text, now()) NOT NULL,
            updated_at TIMESTAMPTZ DEFAULT timezone('utc'::text, now()) NOT NULL
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS public.notes (
            id BIGSERIAL PRIMARY KEY,
            user_id UUID,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            extracted_text TEXT,
            image_filename TEXT,
            image_path TEXT,
            cleaned_image_filename TEXT,
            cleaned_image_path TEXT,
            image_metadata JSONB,
            ai_insights JSONB,
            handwriting_style TEXT DEFAULT 'caveat',
            tags JSONB DEFAULT '[]'::jsonb,
            source_image_filename TEXT,
            segment_index INTEGER DEFAULT 0,
            is_favorite BOOLEAN DEFAULT FALSE,
            is_demo BOOLEAN DEFAULT FALSE,
            created_at TIMESTAMPTZ DEFAULT timezone('utc'::text, now()) NOT NULL,
            updated_at TIMESTAMPTZ DEFAULT timezone('utc'::text, now()) NOT NULL
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS public.notebook_chat_messages (
            id BIGSERIAL PRIMARY KEY,
            notebook_id BIGINT REFERENCES public.notebooks(id) ON DELETE CASCADE NOT NULL,
            user_id UUID,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            citations JSONB DEFAULT '[]'::jsonb,
            model_used TEXT,
            created_at TIMESTAMPTZ DEFAULT timezone('utc'::text, now()) NOT NULL
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS public.workspace_chat_messages (
            id BIGSERIAL PRIMARY KEY,
            user_id UUID,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            citations JSONB DEFAULT '[]'::jsonb,
            model_used TEXT,
            created_at TIMESTAMPTZ DEFAULT timezone('utc'::text, now()) NOT NULL
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS public.llm_telemetry_logs (
            id BIGSERIAL PRIMARY KEY,
            user_id UUID,
            request_type TEXT NOT NULL,
            model_used TEXT NOT NULL,
            is_fallback BOOLEAN DEFAULT FALSE,
            fallback_reason TEXT DEFAULT 'none',
            latency_ms INTEGER NOT NULL DEFAULT 0,
            prompt_tokens INTEGER DEFAULT 0,
            completion_tokens INTEGER DEFAULT 0,
            total_tokens INTEGER DEFAULT 0,
            estimated_cost_usd DOUBLE PRECISION DEFAULT 0.0,
            status TEXT DEFAULT 'success',
            error_message TEXT,
            created_at TIMESTAMPTZ DEFAULT timezone('utc'::text, now()) NOT NULL
        );
        """,
        # Ensure columns added after initial supabase_schema.sql exist
        "ALTER TABLE public.notebooks ADD COLUMN IF NOT EXISTS user_id UUID;",
        "ALTER TABLE public.notebooks ADD COLUMN IF NOT EXISTS is_demo BOOLEAN DEFAULT FALSE;",
        "ALTER TABLE public.notebooks ADD COLUMN IF NOT EXISTS cover_image TEXT;",
        "ALTER TABLE public.notebook_pages ADD COLUMN IF NOT EXISTS user_id UUID;",
        "ALTER TABLE public.notebook_pages ADD COLUMN IF NOT EXISTS extracted_text TEXT;",
        "ALTER TABLE public.notebook_pages ADD COLUMN IF NOT EXISTS image_metadata JSONB;",
        "ALTER TABLE public.notebook_pages ADD COLUMN IF NOT EXISTS ai_summary JSONB;",
        "ALTER TABLE public.notes ADD COLUMN IF NOT EXISTS user_id UUID;",
        "ALTER TABLE public.notes ADD COLUMN IF NOT EXISTS is_demo BOOLEAN DEFAULT FALSE;",
        "CREATE INDEX IF NOT EXISTS idx_notes_user_id ON public.notes(user_id);",
        "CREATE INDEX IF NOT EXISTS idx_notebooks_user_id ON public.notebooks(user_id);",
        "CREATE INDEX IF NOT EXISTS idx_pages_notebook_order ON public.notebook_pages(notebook_id, page_number ASC);",
        "CREATE INDEX IF NOT EXISTS idx_chat_notebook ON public.notebook_chat_messages(notebook_id, created_at ASC);",
        "CREATE INDEX IF NOT EXISTS idx_workspace_chat_user_id ON public.workspace_chat_messages(user_id);",
        "CREATE INDEX IF NOT EXISTS idx_telemetry_created ON public.llm_telemetry_logs(created_at DESC);"
    ]
    for stmt in statements:
        cursor.execute(stmt)
    conn.commit()
    conn.close()


def _init_sqlite_schema(conn):
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            extracted_text TEXT,
            image_filename TEXT,
            image_path TEXT,
            cleaned_image_filename TEXT,
            cleaned_image_path TEXT,
            image_metadata TEXT,
            ai_insights TEXT,
            handwriting_style TEXT DEFAULT 'caveat',
            tags TEXT,
            source_image_filename TEXT,
            segment_index INTEGER DEFAULT 0,
            is_favorite INTEGER DEFAULT 0,
            is_demo INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notebooks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT,
            title TEXT NOT NULL,
            description TEXT,
            subject_tag TEXT DEFAULT 'General',
            cover_color TEXT DEFAULT '#6366f1',
            cover_image TEXT,
            is_favorite INTEGER DEFAULT 0,
            is_demo INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notebook_pages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            notebook_id INTEGER NOT NULL,
            user_id TEXT,
            page_number INTEGER NOT NULL DEFAULT 1,
            title TEXT,
            content TEXT NOT NULL,
            extracted_text TEXT,
            image_filename TEXT,
            image_path TEXT,
            cleaned_image_path TEXT,
            image_metadata TEXT,
            ai_summary TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (notebook_id) REFERENCES notebooks(id) ON DELETE CASCADE
        );
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notebook_chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            notebook_id INTEGER NOT NULL,
            user_id TEXT,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            citations TEXT,
            model_used TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (notebook_id) REFERENCES notebooks(id) ON DELETE CASCADE
        );
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS workspace_chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            citations TEXT,
            model_used TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS llm_telemetry_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT,
            request_type TEXT NOT NULL,
            model_used TEXT NOT NULL,
            is_fallback INTEGER DEFAULT 0,
            fallback_reason TEXT DEFAULT 'none',
            latency_ms INTEGER NOT NULL DEFAULT 0,
            prompt_tokens INTEGER DEFAULT 0,
            completion_tokens INTEGER DEFAULT 0,
            total_tokens INTEGER DEFAULT 0,
            estimated_cost_usd REAL DEFAULT 0.0,
            status TEXT DEFAULT 'success',
            error_message TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)

    migrations = {
        "notes": {
            "user_id": "TEXT",
            "cleaned_image_filename": "TEXT",
            "cleaned_image_path": "TEXT",
            "ai_insights": "TEXT",
            "handwriting_style": "TEXT DEFAULT 'caveat'",
            "source_image_filename": "TEXT",
            "segment_index": "INTEGER DEFAULT 0",
            "is_demo": "INTEGER DEFAULT 0"
        },
        "notebooks": {
            "user_id": "TEXT",
            "cover_image": "TEXT",
            "is_demo": "INTEGER DEFAULT 0"
        },
        "notebook_pages": {
            "user_id": "TEXT",
            "cleaned_image_path": "TEXT"
        },
        "notebook_chat_messages": {
            "user_id": "TEXT"
        },
        "workspace_chat_messages": {
            "user_id": "TEXT"
        },
        "llm_telemetry_logs": {
            "user_id": "TEXT"
        }
    }

    for table, cols in migrations.items():
        cursor.execute(f"PRAGMA table_info({table});")
        existing_cols = {row["name"] for row in cursor.fetchall()}
        for col, col_type in cols.items():
            if col not in existing_cols:
                try:
                    cursor.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type};")
                except Exception:
                    pass

    cursor.execute("CREATE INDEX IF NOT EXISTS idx_notes_created_at ON notes(created_at DESC);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_notes_is_favorite ON notes(is_favorite);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_notes_source_img ON notes(source_image_filename);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_notes_user_id ON notes(user_id);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_notebooks_created ON notebooks(created_at DESC);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_notebooks_user_id ON notebooks(user_id);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_pages_notebook_order ON notebook_pages(notebook_id, page_number ASC);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_chat_notebook ON notebook_chat_messages(notebook_id, created_at ASC);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_workspace_chat_created ON workspace_chat_messages(created_at ASC);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_workspace_chat_user_id ON workspace_chat_messages(user_id);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_telemetry_created ON llm_telemetry_logs(created_at DESC);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_telemetry_model ON llm_telemetry_logs(model_used);")

    conn.commit()
    conn.close()


def init_db(db_path=None):
    """Initializes database tables, indexes, and column migrations for SQLite or PostgreSQL."""
    conn = get_db_connection(db_path)
    if is_postgres_active(db_path):
        _init_postgres_schema(conn)
    else:
        _init_sqlite_schema(conn)


def parse_note_row(row):
    """Converts a DB row into a clean dictionary with parsed JSON fields and ISO timestamps."""
    if not row:
        return None
    d = dict(row)

    d["image_metadata"] = _parse_json_field(d.get("image_metadata"), default=None)
    d["ai_insights"] = _parse_json_field(d.get("ai_insights"), default=None)

    raw_tags = d.get("tags")
    if isinstance(raw_tags, list):
        d["tags"] = raw_tags
    elif raw_tags:
        parsed = _parse_json_field(raw_tags, default=None)
        if isinstance(parsed, list):
            d["tags"] = parsed
        elif isinstance(raw_tags, str):
            d["tags"] = [t.strip() for t in raw_tags.split(",") if t.strip()]
        else:
            d["tags"] = [str(raw_tags)]
    else:
        d["tags"] = []

    d["is_favorite"] = bool(d.get("is_favorite", False))
    d["is_demo"] = bool(d.get("is_demo", False))
    if d.get("user_id") is not None:
        d["user_id"] = str(d["user_id"])
    d["created_at"] = _serialize_dt(d.get("created_at"))
    d["updated_at"] = _serialize_dt(d.get("updated_at"))
    return d


def parse_notebook_page_row(row):
    """Converts a notebook_page DB row into a clean dict."""
    if not row:
        return None
    d = dict(row)
    d["image_metadata"] = _parse_json_field(d.get("image_metadata"), default=None)
    d["ai_summary"] = _parse_json_field(d.get("ai_summary"), default=None)
    if d.get("user_id") is not None:
        d["user_id"] = str(d["user_id"])
    d["created_at"] = _serialize_dt(d.get("created_at"))
    d["updated_at"] = _serialize_dt(d.get("updated_at"))
    return d


def parse_notebook_row(row, include_pages=False, db_path=None):
    """Parses a notebook row with optional ordered pages."""
    if not row:
        return None
    d = dict(row)
    d["is_favorite"] = bool(d.get("is_favorite", False))
    d["is_demo"] = bool(d.get("is_demo", False))
    if d.get("user_id") is not None:
        d["user_id"] = str(d["user_id"])
    d["created_at"] = _serialize_dt(d.get("created_at"))
    d["updated_at"] = _serialize_dt(d.get("updated_at"))

    if include_pages:
        conn = get_db_connection(db_path)
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM notebook_pages WHERE notebook_id = ? ORDER BY page_number ASC, id ASC",
            (d["id"],)
        )
        page_rows = cursor.fetchall()
        d["pages"] = [parse_notebook_page_row(p) for p in page_rows]
        d["page_count"] = len(d["pages"])
        conn.close()
    return d


def _parse_chat_row(row):
    d = dict(row)
    parsed_citations = _parse_json_field(d.get("citations"), default=[])
    d["citations"] = parsed_citations if isinstance(parsed_citations, list) else []
    if d.get("user_id") is not None:
        d["user_id"] = str(d["user_id"])
    d["created_at"] = _serialize_dt(d.get("created_at"))
    return d


# ==============================================================================
# SINGLE NOTES CRUD
# ==============================================================================

def get_all_notes(search=None, tag=None, favorite_only=False, sort_by="created_at",
                  order="desc", db_path=None, user_id=_UNSET, include_demo=True):
    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    pg = is_postgres_active(db_path)

    query = "SELECT * FROM notes WHERE 1=1"
    params = []

    if user_id is not _UNSET:
        scope_sql, scope_params = _build_read_scope(user_id, include_demo=include_demo)
        query += f" AND {scope_sql}"
        params.extend(scope_params)

    if search:
        query += " AND (title LIKE ? OR content LIKE ? OR extracted_text LIKE ?)"
        search_param = f"%{search}%"
        params.extend([search_param, search_param, search_param])

    if tag:
        tag_col = "CAST(tags AS TEXT)" if pg else "tags"
        query += f" AND {tag_col} LIKE ?"
        params.append(f"%{tag}%")

    if favorite_only:
        query += " AND is_favorite = TRUE"

    valid_sort_fields = {
        "created_at": "created_at",
        "updated_at": "updated_at",
        "title": "title",
        "id": "id"
    }
    sort_column = valid_sort_fields.get(sort_by, "created_at")
    sort_direction = "ASC" if str(order).lower() == "asc" else "DESC"

    query += f" ORDER BY {sort_column} {sort_direction}"

    cursor.execute(query, params)
    rows = cursor.fetchall()
    notes = [parse_note_row(row) for row in rows]
    conn.close()
    return notes


def get_note_by_id(note_id, db_path=None, user_id=_UNSET):
    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM notes WHERE id = ?", (note_id,))
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    parsed = parse_note_row(row)
    if user_id is not _UNSET and not _can_read_row(parsed, user_id):
        return None
    return parsed


def create_note(title, content, extracted_text=None, image_filename=None, image_path=None,
                cleaned_image_filename=None, cleaned_image_path=None, image_metadata=None,
                ai_insights=None, handwriting_style='caveat', tags=None, source_image_filename=None,
                segment_index=0, is_favorite=False, db_path=None, user_id=None, is_demo=False):
    conn = get_db_connection(db_path)
    cursor = conn.cursor()

    meta_json = json.dumps(image_metadata) if image_metadata and isinstance(image_metadata, (dict, list)) else image_metadata
    insights_json = json.dumps(ai_insights) if ai_insights and isinstance(ai_insights, (dict, list)) else ai_insights
    tags_json = json.dumps(tags) if tags and isinstance(tags, list) else (tags or "[]")
    now = _now_ts(db_path)

    cursor.execute("""
        INSERT INTO notes (
            user_id, title, content, extracted_text, image_filename, image_path,
            cleaned_image_filename, cleaned_image_path, image_metadata,
            ai_insights, handwriting_style, tags, source_image_filename,
            segment_index, is_favorite, is_demo, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        user_id, title, content, extracted_text, image_filename, image_path,
        cleaned_image_filename, cleaned_image_path, meta_json,
        insights_json, handwriting_style, tags_json, source_image_filename,
        segment_index, bool(is_favorite), bool(is_demo), now, now
    ))

    note_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return get_note_by_id(note_id, db_path=db_path)


def batch_create_notes(notes_list, db_path=None, user_id=None, is_demo=False):
    if not notes_list:
        return []

    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    created_ids = []
    now = _now_ts(db_path)

    for item in notes_list:
        title = item.get("title", "Untitled Note")
        content = item.get("content", "")
        extracted_text = item.get("extracted_text")
        image_filename = item.get("image_filename")
        image_path = item.get("image_path")
        cleaned_image_filename = item.get("cleaned_image_filename")
        cleaned_image_path = item.get("cleaned_image_path")
        image_metadata = item.get("image_metadata")
        ai_insights = item.get("ai_insights")
        handwriting_style = item.get("handwriting_style", "caveat")
        tags = item.get("tags", [])
        source_image_filename = item.get("source_image_filename") or image_filename
        segment_index = item.get("segment_index", 0)
        is_favorite = bool(item.get("is_favorite", False))
        item_user_id = item.get("user_id", user_id)
        item_is_demo = bool(item.get("is_demo", is_demo))

        meta_json = json.dumps(image_metadata) if image_metadata and isinstance(image_metadata, (dict, list)) else image_metadata
        insights_json = json.dumps(ai_insights) if ai_insights and isinstance(ai_insights, (dict, list)) else ai_insights
        tags_json = json.dumps(tags) if tags and isinstance(tags, list) else (tags or "[]")

        cursor.execute("""
            INSERT INTO notes (
                user_id, title, content, extracted_text, image_filename, image_path,
                cleaned_image_filename, cleaned_image_path, image_metadata,
                ai_insights, handwriting_style, tags, source_image_filename,
                segment_index, is_favorite, is_demo, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            item_user_id, title, content, extracted_text, image_filename, image_path,
            cleaned_image_filename, cleaned_image_path, meta_json,
            insights_json, handwriting_style, tags_json, source_image_filename,
            segment_index, is_favorite, item_is_demo, now, now
        ))
        created_ids.append(cursor.lastrowid)

    conn.commit()
    conn.close()

    return [get_note_by_id(nid, db_path=db_path) for nid in created_ids]


def update_note(note_id, title=None, content=None, handwriting_style=None, tags=None,
                is_favorite=None, ai_insights=None, db_path=None, user_id=_UNSET):
    existing = get_note_by_id(note_id, db_path=db_path)
    if not existing:
        return None
    if user_id is not _UNSET and not _can_mutate_row(existing, user_id):
        return None

    conn = get_db_connection(db_path)
    cursor = conn.cursor()

    updates = []
    params = []

    if title is not None:
        updates.append("title = ?")
        params.append(title)

    if content is not None:
        updates.append("content = ?")
        params.append(content)

    if handwriting_style is not None:
        updates.append("handwriting_style = ?")
        params.append(handwriting_style)

    if tags is not None:
        updates.append("tags = ?")
        params.append(json.dumps(tags) if isinstance(tags, list) else tags)

    if is_favorite is not None:
        updates.append("is_favorite = ?")
        params.append(bool(is_favorite))

    if ai_insights is not None:
        updates.append("ai_insights = ?")
        params.append(json.dumps(ai_insights) if isinstance(ai_insights, (dict, list)) else ai_insights)

    if not updates:
        conn.close()
        return existing

    updates.append("updated_at = ?")
    params.append(_now_ts(db_path))
    params.append(note_id)

    cursor.execute(f"UPDATE notes SET {', '.join(updates)} WHERE id = ?", params)
    conn.commit()
    conn.close()

    return get_note_by_id(note_id, db_path=db_path)


def delete_note(note_id, db_path=None, user_id=_UNSET):
    note = get_note_by_id(note_id, db_path=db_path)
    if not note:
        return None
    if user_id is not _UNSET and not _can_mutate_row(note, user_id):
        return None

    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM notes WHERE id = ?", (note_id,))
    conn.commit()
    conn.close()
    return note


# ==============================================================================
# MULTI-PAGE NOTEBOOKS CRUD
# ==============================================================================

def create_notebook(title, description="", subject_tag="General", cover_color="#6366f1",
                    is_favorite=False, db_path=None, user_id=None, is_demo=False):
    """Creates a new Notebook container."""
    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    now = _now_ts(db_path)

    cursor.execute("""
        INSERT INTO notebooks (
            user_id, title, description, subject_tag, cover_color,
            is_favorite, is_demo, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (user_id, title, description, subject_tag, cover_color, bool(is_favorite), bool(is_demo), now, now))

    notebook_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return get_notebook_by_id(notebook_id, include_pages=True, db_path=db_path)


def get_all_notebooks(search=None, subject=None, db_path=None, user_id=_UNSET, include_demo=True):
    """Fetches all accessible notebooks with their page counts and cover image."""
    conn = get_db_connection(db_path)
    cursor = conn.cursor()

    query = """
        SELECT n.*, COUNT(p.id) as page_count, COALESCE(MIN(p.image_path), n.cover_image) as cover_image
        FROM notebooks n
        LEFT JOIN notebook_pages p ON n.id = p.notebook_id
        WHERE 1=1
    """
    params = []

    if user_id is not _UNSET:
        scope_sql, scope_params = _build_read_scope(user_id, alias="n", include_demo=include_demo)
        query += f" AND {scope_sql}"
        params.extend(scope_params)

    if search:
        query += " AND (n.title LIKE ? OR n.description LIKE ? OR n.subject_tag LIKE ?)"
        s = f"%{search}%"
        params.extend([s, s, s])

    if subject:
        query += " AND n.subject_tag = ?"
        params.append(subject)

    query += " GROUP BY n.id ORDER BY n.updated_at DESC"

    cursor.execute(query, params)
    rows = cursor.fetchall()
    notebooks = []
    for r in rows:
        nb = dict(r)
        nb["is_favorite"] = bool(nb.get("is_favorite", False))
        nb["is_demo"] = bool(nb.get("is_demo", False))
        if nb.get("user_id") is not None:
            nb["user_id"] = str(nb["user_id"])
        nb["created_at"] = _serialize_dt(nb.get("created_at"))
        nb["updated_at"] = _serialize_dt(nb.get("updated_at"))
        notebooks.append(nb)

    conn.close()
    return notebooks


def get_notebook_by_id(notebook_id, include_pages=True, db_path=None, user_id=_UNSET):
    """Fetches a single notebook by ID with all its ordered pages."""
    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM notebooks WHERE id = ?", (notebook_id,))
    row = cursor.fetchone()
    conn.close()

    if not row:
        return None
    parsed = parse_notebook_row(row, include_pages=include_pages, db_path=db_path)
    if user_id is not _UNSET and not _can_read_row(parsed, user_id):
        return None
    return parsed


def update_notebook(notebook_id, title=None, description=None, subject_tag=None,
                    cover_color=None, is_favorite=None, db_path=None, user_id=_UNSET):
    """Updates notebook title, description, subject, or cover color."""
    existing = get_notebook_by_id(notebook_id, include_pages=False, db_path=db_path)
    if not existing:
        return None
    if user_id is not _UNSET and not _can_mutate_row(existing, user_id):
        return None

    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    updates = []
    params = []

    if title is not None:
        updates.append("title = ?")
        params.append(title.strip())
    if description is not None:
        updates.append("description = ?")
        params.append(description.strip())
    if subject_tag is not None:
        updates.append("subject_tag = ?")
        params.append(subject_tag.strip())
    if cover_color is not None:
        updates.append("cover_color = ?")
        params.append(cover_color)
    if is_favorite is not None:
        updates.append("is_favorite = ?")
        params.append(bool(is_favorite))

    if updates:
        updates.append("updated_at = ?")
        params.append(_now_ts(db_path))
        params.append(notebook_id)
        cursor.execute(f"UPDATE notebooks SET {', '.join(updates)} WHERE id = ?", params)
        conn.commit()

    conn.close()
    return get_notebook_by_id(notebook_id, include_pages=True, db_path=db_path)


def delete_notebook(notebook_id, db_path=None, user_id=_UNSET):
    """Deletes a notebook and cascades to all its pages."""
    nb = get_notebook_by_id(notebook_id, include_pages=True, db_path=db_path)
    if not nb:
        return None
    if user_id is not _UNSET and not _can_mutate_row(nb, user_id):
        return None

    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM notebook_pages WHERE notebook_id = ?", (notebook_id,))
    cursor.execute("DELETE FROM notebooks WHERE id = ?", (notebook_id,))
    conn.commit()
    conn.close()
    return nb


# ==============================================================================
# NOTEBOOK PAGES CRUD
# ==============================================================================

def add_notebook_page(notebook_id, content, title=None, extracted_text=None, image_filename=None,
                      image_path=None, image_metadata=None, ai_summary=None, page_number=None,
                      db_path=None, user_id=_UNSET):
    """Appends a new page to a notebook."""
    nb = get_notebook_by_id(notebook_id, include_pages=False, db_path=db_path)
    if not nb:
        return None
    if user_id is not _UNSET and not _can_mutate_row(nb, user_id):
        return None

    page_owner = nb.get("user_id") if user_id is _UNSET else user_id

    conn = get_db_connection(db_path)
    cursor = conn.cursor()

    if page_number is None:
        cursor.execute("SELECT COALESCE(MAX(page_number), 0) + 1 AS next_num FROM notebook_pages WHERE notebook_id = ?", (notebook_id,))
        next_row = cursor.fetchone()
        page_number = next_row["next_num"] if isinstance(next_row, dict) or hasattr(next_row, "keys") else next_row[0]

    now = _now_ts(db_path)
    meta_json = json.dumps(image_metadata) if image_metadata and isinstance(image_metadata, (dict, list)) else image_metadata
    summary_json = json.dumps(ai_summary) if ai_summary and isinstance(ai_summary, (dict, list)) else ai_summary

    cursor.execute("""
        INSERT INTO notebook_pages (
            notebook_id, user_id, page_number, title, content, extracted_text,
            image_filename, image_path, image_metadata, ai_summary,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        notebook_id, page_owner, page_number, title or f"Page {page_number}",
        content, extracted_text or content, image_filename, image_path,
        meta_json, summary_json, now, now
    ))

    page_id = cursor.lastrowid
    cursor.execute("UPDATE notebooks SET updated_at = ? WHERE id = ?", (now, notebook_id))
    conn.commit()
    conn.close()

    return get_notebook_page_by_id(page_id, db_path=db_path)


def get_notebook_page_by_id(page_id, db_path=None):
    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM notebook_pages WHERE id = ?", (page_id,))
    row = cursor.fetchone()
    conn.close()
    return parse_notebook_page_row(row) if row else None


def update_notebook_page(page_id, title=None, content=None, page_number=None,
                         db_path=None, user_id=_UNSET, notebook_id=None):
    existing = get_notebook_page_by_id(page_id, db_path=db_path)
    if not existing:
        return None
    if notebook_id is not None and existing["notebook_id"] != notebook_id:
        return None
    if user_id is not _UNSET:
        nb = get_notebook_by_id(existing["notebook_id"], include_pages=False, db_path=db_path)
        if not _can_mutate_row(nb, user_id):
            return None

    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    updates = []
    params = []

    if title is not None:
        updates.append("title = ?")
        params.append(title.strip())
    if content is not None:
        updates.append("content = ?")
        params.append(content)
    if page_number is not None:
        updates.append("page_number = ?")
        params.append(page_number)

    if updates:
        now = _now_ts(db_path)
        updates.append("updated_at = ?")
        params.append(now)
        params.append(page_id)
        cursor.execute(f"UPDATE notebook_pages SET {', '.join(updates)} WHERE id = ?", params)
        cursor.execute("UPDATE notebooks SET updated_at = ? WHERE id = ?", (now, existing["notebook_id"]))
        conn.commit()

    conn.close()
    return get_notebook_page_by_id(page_id, db_path=db_path)


def delete_notebook_page(page_id, db_path=None, user_id=_UNSET, notebook_id=None):
    existing = get_notebook_page_by_id(page_id, db_path=db_path)
    if not existing:
        return None
    if notebook_id is not None and existing["notebook_id"] != notebook_id:
        return None
    if user_id is not _UNSET:
        nb = get_notebook_by_id(existing["notebook_id"], include_pages=False, db_path=db_path)
        if not _can_mutate_row(nb, user_id):
            return None

    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM notebook_pages WHERE id = ?", (page_id,))

    cursor.execute("""
        SELECT id FROM notebook_pages
        WHERE notebook_id = ?
        ORDER BY page_number ASC, id ASC
    """, (existing["notebook_id"],))
    remaining = cursor.fetchall()
    for idx, r in enumerate(remaining):
        cursor.execute("UPDATE notebook_pages SET page_number = ? WHERE id = ?", (idx + 1, r["id"]))

    now = _now_ts(db_path)
    cursor.execute("UPDATE notebooks SET updated_at = ? WHERE id = ?", (now, existing["notebook_id"]))
    conn.commit()
    conn.close()
    return existing


def reorder_notebook_pages(notebook_id, page_ids_in_order, db_path=None, user_id=_UNSET):
    """Reorders pages in a notebook according to a list of page IDs."""
    nb = get_notebook_by_id(notebook_id, include_pages=False, db_path=db_path)
    if not nb:
        return None
    if user_id is not _UNSET and not _can_mutate_row(nb, user_id):
        return None

    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    now = _now_ts(db_path)

    for idx, pid in enumerate(page_ids_in_order):
        cursor.execute("""
            UPDATE notebook_pages
            SET page_number = ?, updated_at = ?
            WHERE id = ? AND notebook_id = ?
        """, (idx + 1, now, pid, notebook_id))

    cursor.execute("UPDATE notebooks SET updated_at = ? WHERE id = ?", (now, notebook_id))
    conn.commit()
    conn.close()
    return get_notebook_by_id(notebook_id, include_pages=True, db_path=db_path)


def get_stats(upload_folder=None, db_path=None, user_id=_UNSET):
    """Calculates summary metrics across single notes and multi-page notebooks."""
    conn = get_db_connection(db_path)
    cursor = conn.cursor()

    if user_id is not _UNSET:
        n_scope, n_params = _build_read_scope(user_id, include_demo=True)
        nb_scope, nb_params = _build_read_scope(user_id, alias="n", include_demo=True)
    else:
        n_scope, n_params = "1=1", []
        nb_scope, nb_params = "1=1", []

    cursor.execute(f"SELECT COUNT(*) as total_notes FROM notes WHERE {n_scope}", n_params)
    total_notes = cursor.fetchone()["total_notes"]

    cursor.execute(f"SELECT COUNT(*) as favorite_notes FROM notes WHERE is_favorite = TRUE AND {n_scope}", n_params)
    favorite_notes = cursor.fetchone()["favorite_notes"]

    cursor.execute(f"SELECT COUNT(*) as total_notebooks FROM notebooks n WHERE {nb_scope}", nb_params)
    total_notebooks = cursor.fetchone()["total_notebooks"]

    cursor.execute(f"""
        SELECT COUNT(p.id) as total_notebook_pages
        FROM notebook_pages p
        JOIN notebooks n ON n.id = p.notebook_id
        WHERE {nb_scope}
    """, nb_params)
    total_notebook_pages = cursor.fetchone()["total_notebook_pages"]

    cursor.execute(f"SELECT tags FROM notes WHERE tags IS NOT NULL AND {n_scope}", n_params)
    all_tags = set()
    for r in cursor.fetchall():
        raw = r["tags"]
        t_list = _parse_json_field(raw, default=[])
        if isinstance(t_list, list):
            all_tags.update(t_list)

    conn.close()

    storage_bytes = 0
    file_count = 0
    if upload_folder and os.path.exists(upload_folder):
        for f in os.listdir(upload_folder):
            fp = os.path.join(upload_folder, f)
            if os.path.isfile(fp) and not f.startswith('.'):
                storage_bytes += os.path.getsize(fp)
                file_count += 1

    return {
        "total_notes": total_notes,
        "favorite_notes": favorite_notes,
        "total_notebooks": total_notebooks,
        "total_notebook_pages": total_notebook_pages,
        "unique_tags_count": len(all_tags),
        "tags": sorted(list(all_tags)),
        "storage_used_bytes": storage_bytes,
        "storage_used_mb": round(storage_bytes / (1024 * 1024), 2),
        "uploaded_files_count": file_count
    }


def get_notebook_chat_messages(notebook_id, db_path=None, user_id=_UNSET):
    """Retrieves all chat messages for a specific notebook in chronological order."""
    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    if user_id is not _UNSET:
        if user_id:
            cursor.execute("""
                SELECT * FROM notebook_chat_messages
                WHERE notebook_id = ? AND (user_id = ? OR user_id IS NULL)
                ORDER BY created_at ASC, id ASC
            """, (notebook_id, str(user_id)))
        else:
            cursor.execute("""
                SELECT * FROM notebook_chat_messages
                WHERE notebook_id = ? AND user_id IS NULL
                ORDER BY created_at ASC, id ASC
            """, (notebook_id,))
    else:
        cursor.execute("""
            SELECT * FROM notebook_chat_messages
            WHERE notebook_id = ?
            ORDER BY created_at ASC, id ASC
        """, (notebook_id,))
    rows = cursor.fetchall()
    conn.close()
    return [_parse_chat_row(r) for r in rows]


def save_notebook_chat_message(notebook_id, role, content, citations=None, model_used=None,
                               db_path=None, user_id=None):
    """Saves a user or assistant chat message to the notebook's conversation history."""
    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    cit_json = json.dumps(citations or []) if citations else None

    cursor.execute("""
        INSERT INTO notebook_chat_messages (notebook_id, user_id, role, content, citations, model_used)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (notebook_id, user_id, role, content, cit_json, model_used))
    msg_id = cursor.lastrowid
    conn.commit()

    cursor.execute("SELECT * FROM notebook_chat_messages WHERE id = ?", (msg_id,))
    row = cursor.fetchone()
    conn.close()
    return _parse_chat_row(row)


def clear_notebook_chat_messages(notebook_id, db_path=None, user_id=_UNSET):
    """Clears conversation history for a specific notebook."""
    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    if user_id is not _UNSET:
        if user_id:
            cursor.execute("DELETE FROM notebook_chat_messages WHERE notebook_id = ? AND user_id = ?", (notebook_id, str(user_id)))
        else:
            cursor.execute("DELETE FROM notebook_chat_messages WHERE notebook_id = ? AND user_id IS NULL", (notebook_id,))
    else:
        cursor.execute("DELETE FROM notebook_chat_messages WHERE notebook_id = ?", (notebook_id,))
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    return deleted


# =========================================================================
# GLOBAL WORKSPACE FEDERATED RAG & CHAT
# =========================================================================

def get_all_workspace_knowledge(db_path=None, user_id=_UNSET):
    """Retrieves complete knowledge base across all accessible notebooks and notes."""
    all_notebooks = get_all_notebooks(db_path=db_path, user_id=user_id)
    notebooks_with_pages = []
    for nb in all_notebooks:
        full_nb = get_notebook_by_id(nb["id"], include_pages=True, db_path=db_path, user_id=user_id)
        if full_nb:
            notebooks_with_pages.append(full_nb)

    all_notes = get_all_notes(db_path=db_path, user_id=user_id)
    return {
        "notebooks": notebooks_with_pages,
        "notes": all_notes
    }


def get_workspace_chat_messages(db_path=None, user_id=_UNSET):
    """Retrieves global workspace chat messages in chronological order."""
    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    if user_id is not _UNSET:
        if user_id:
            cursor.execute("""
                SELECT * FROM workspace_chat_messages
                WHERE user_id = ?
                ORDER BY created_at ASC, id ASC
            """, (str(user_id),))
        else:
            cursor.execute("""
                SELECT * FROM workspace_chat_messages
                WHERE user_id IS NULL
                ORDER BY created_at ASC, id ASC
            """)
    else:
        cursor.execute("""
            SELECT * FROM workspace_chat_messages
            ORDER BY created_at ASC, id ASC
        """)
    rows = cursor.fetchall()
    conn.close()
    return [_parse_chat_row(r) for r in rows]


def save_workspace_chat_message(role, content, citations=None, model_used=None,
                                db_path=None, user_id=None):
    """Saves a global workspace user query or assistant reply to history."""
    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    cit_json = json.dumps(citations or []) if citations else None

    cursor.execute("""
        INSERT INTO workspace_chat_messages (user_id, role, content, citations, model_used)
        VALUES (?, ?, ?, ?, ?)
    """, (user_id, role, content, cit_json, model_used))
    msg_id = cursor.lastrowid
    conn.commit()

    cursor.execute("SELECT * FROM workspace_chat_messages WHERE id = ?", (msg_id,))
    row = cursor.fetchone()
    conn.close()
    return _parse_chat_row(row)


def clear_workspace_chat_messages(db_path=None, user_id=_UNSET):
    """Clears global workspace conversation history."""
    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    if user_id is not _UNSET:
        if user_id:
            cursor.execute("DELETE FROM workspace_chat_messages WHERE user_id = ?", (str(user_id),))
        else:
            cursor.execute("DELETE FROM workspace_chat_messages WHERE user_id IS NULL")
    else:
        cursor.execute("DELETE FROM workspace_chat_messages")
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    return deleted


# ==============================================================================
# LLMOps Telemetry Logging & Observability Analytics
# ==============================================================================

def log_llm_telemetry(request_type, model_used, is_fallback=False, fallback_reason="none",
                      latency_ms=0, prompt_tokens=0, completion_tokens=0, total_tokens=0,
                      estimated_cost_usd=0.0, status="success", error_message=None,
                      db_path=None, user_id=None):
    """Logs an LLM, OCR, or RAG request execution for real-time LLMOps telemetry."""
    try:
        conn = get_db_connection(db_path)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO llm_telemetry_logs (
                user_id, request_type, model_used, is_fallback, fallback_reason,
                latency_ms, prompt_tokens, completion_tokens, total_tokens,
                estimated_cost_usd, status, error_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id, request_type, model_used, bool(is_fallback), fallback_reason or "none",
            int(latency_ms), int(prompt_tokens), int(completion_tokens), int(total_tokens),
            float(estimated_cost_usd), status or "success", error_message
        ))
        log_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return log_id
    except Exception as e:
        print(f"[Telemetry Error] Failed to log telemetry: {e}")
        return None


def get_llm_telemetry_stats(db_path=None):
    """Calculates aggregate LLMOps observability metrics."""
    conn = get_db_connection(db_path)
    cursor = conn.cursor()

    cursor.execute("SELECT COUNT(*) as total_requests FROM llm_telemetry_logs")
    total_reqs = cursor.fetchone()["total_requests"] or 0

    cursor.execute("""
        SELECT
            AVG(latency_ms) as avg_latency_ms,
            MIN(latency_ms) as min_latency_ms,
            MAX(latency_ms) as max_latency_ms,
            SUM(total_tokens) as total_tokens,
            SUM(prompt_tokens) as total_prompt_tokens,
            SUM(completion_tokens) as total_completion_tokens,
            SUM(estimated_cost_usd) as total_estimated_cost_usd
        FROM llm_telemetry_logs
    """)
    agg_row = cursor.fetchone()

    cursor.execute("""
        SELECT model_used, COUNT(*) as count, AVG(latency_ms) as avg_latency, SUM(total_tokens) as tokens
        FROM llm_telemetry_logs
        GROUP BY model_used
        ORDER BY count DESC
    """)
    model_rows = [dict(r) for r in cursor.fetchall()]

    cursor.execute("""
        SELECT request_type, COUNT(*) as count, AVG(latency_ms) as avg_latency
        FROM llm_telemetry_logs
        GROUP BY request_type
        ORDER BY count DESC
    """)
    type_rows = [dict(r) for r in cursor.fetchall()]

    cursor.execute("SELECT COUNT(*) as fallback_count FROM llm_telemetry_logs WHERE is_fallback = TRUE")
    fallbacks = cursor.fetchone()["fallback_count"] or 0

    cursor.execute("SELECT COUNT(*) as error_count FROM llm_telemetry_logs WHERE status = 'error'")
    errors = cursor.fetchone()["error_count"] or 0

    conn.close()

    fallback_rate = round((fallbacks / total_reqs * 100), 1) if total_reqs > 0 else 0.0
    error_rate = round((errors / total_reqs * 100), 1) if total_reqs > 0 else 0.0

    return {
        "total_requests": total_reqs,
        "avg_latency_ms": round(float(agg_row["avg_latency_ms"] or 0), 1),
        "min_latency_ms": round(float(agg_row["min_latency_ms"] or 0), 1),
        "max_latency_ms": round(float(agg_row["max_latency_ms"] or 0), 1),
        "total_tokens": int(agg_row["total_tokens"] or 0),
        "total_prompt_tokens": int(agg_row["total_prompt_tokens"] or 0),
        "total_completion_tokens": int(agg_row["total_completion_tokens"] or 0),
        "total_estimated_cost_usd": round(float(agg_row["total_estimated_cost_usd"] or 0.0), 5),
        "fallback_count": fallbacks,
        "fallback_rate_pct": fallback_rate,
        "error_count": errors,
        "error_rate_pct": error_rate,
        "models_breakdown": model_rows,
        "request_types_breakdown": type_rows
    }


def get_llm_telemetry_recent(limit=50, db_path=None):
    """Retrieves recent individual LLMOps execution telemetry logs."""
    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM llm_telemetry_logs
        ORDER BY created_at DESC, id DESC
        LIMIT ?
    """, (limit,))
    rows = []
    for r in cursor.fetchall():
        d = dict(r)
        d["is_fallback"] = bool(d.get("is_fallback", False))
        d["created_at"] = _serialize_dt(d.get("created_at"))
        rows.append(d)
    conn.close()
    return rows


def clear_llm_telemetry(db_path=None):
    """Clears all telemetry logs."""
    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM llm_telemetry_logs")
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    return deleted

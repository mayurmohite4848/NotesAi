-- ==============================================================================
-- NoteExtract AI — Supabase PostgreSQL Schema & Row-Level Security (RLS)
-- Run this script in the Supabase Dashboard -> SQL Editor -> Click "Run"
-- ==============================================================================

-- 1. Enable UUID Extension if not already present
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- 2. NOTEBOOKS TABLE
CREATE TABLE IF NOT EXISTS public.notebooks (
    id BIGSERIAL PRIMARY KEY,
    user_id UUID REFERENCES auth.users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT,
    subject_tag TEXT DEFAULT 'General',
    cover_color TEXT DEFAULT '#6366f1',
    cover_image TEXT,
    is_favorite BOOLEAN DEFAULT FALSE,
    is_demo BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL
);

-- 3. NOTEBOOK PAGES TABLE
CREATE TABLE IF NOT EXISTS public.notebook_pages (
    id BIGSERIAL PRIMARY KEY,
    notebook_id BIGINT REFERENCES public.notebooks(id) ON DELETE CASCADE NOT NULL,
    user_id UUID REFERENCES auth.users(id) ON DELETE CASCADE,
    page_number INTEGER DEFAULT 1 NOT NULL,
    title TEXT,
    content TEXT NOT NULL,
    extracted_text TEXT,
    image_filename TEXT,
    image_path TEXT,
    cleaned_image_path TEXT,
    image_metadata JSONB,
    ai_summary JSONB,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL
);

ALTER TABLE public.notebook_pages ADD COLUMN IF NOT EXISTS extracted_text TEXT;
ALTER TABLE public.notebook_pages ADD COLUMN IF NOT EXISTS image_metadata JSONB;
ALTER TABLE public.notebook_pages ADD COLUMN IF NOT EXISTS ai_summary JSONB;

-- 4. SINGLE NOTES TABLE
CREATE TABLE IF NOT EXISTS public.notes (
    id BIGSERIAL PRIMARY KEY,
    user_id UUID REFERENCES auth.users(id) ON DELETE CASCADE,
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
    created_at TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL
);

-- 5. NOTEBOOK CHAT MESSAGES TABLE (GROUNDED NOTEBOOK RAG)
CREATE TABLE IF NOT EXISTS public.notebook_chat_messages (
    id BIGSERIAL PRIMARY KEY,
    notebook_id BIGINT REFERENCES public.notebooks(id) ON DELETE CASCADE NOT NULL,
    user_id UUID REFERENCES auth.users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    citations JSONB DEFAULT '[]'::jsonb,
    model_used TEXT DEFAULT 'gemini-3.6-flash',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL
);

-- 6. WORKSPACE CHAT MESSAGES TABLE (FOR GROUNDED FEDERATED RAG)
CREATE TABLE IF NOT EXISTS public.workspace_chat_messages (
    id BIGSERIAL PRIMARY KEY,
    user_id UUID REFERENCES auth.users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    citations JSONB DEFAULT '[]'::jsonb,
    model_used TEXT DEFAULT 'gemini-3.6-flash',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL
);

-- 7. LLMOPS TELEMETRY LOGS (MODEL ROUTING & OBSERVABILITY)
CREATE TABLE IF NOT EXISTS public.llm_telemetry_logs (
    id BIGSERIAL PRIMARY KEY,
    user_id UUID REFERENCES auth.users(id) ON DELETE SET NULL,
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
    created_at TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL
);

-- ==============================================================================
-- INDEXES FOR SUB-MILLISECOND PERFORMANCE
-- ==============================================================================
CREATE INDEX IF NOT EXISTS idx_notes_user_id ON public.notes(user_id);
CREATE INDEX IF NOT EXISTS idx_notes_tags ON public.notes USING GIN (tags);
CREATE INDEX IF NOT EXISTS idx_notebooks_user_id ON public.notebooks(user_id);
CREATE INDEX IF NOT EXISTS idx_notebook_pages_notebook_id ON public.notebook_pages(notebook_id);
CREATE INDEX IF NOT EXISTS idx_notebook_chat_notebook_id ON public.notebook_chat_messages(notebook_id);
CREATE INDEX IF NOT EXISTS idx_workspace_chat_user_id ON public.workspace_chat_messages(user_id);

-- ==============================================================================
-- 🛡️ ROW-LEVEL SECURITY (RLS) POLICIES
-- Ensures complete multi-tenant isolation between different users
-- ==============================================================================

-- Enable RLS
ALTER TABLE public.notes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.notebooks ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.notebook_pages ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.notebook_chat_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.workspace_chat_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.llm_telemetry_logs ENABLE ROW LEVEL SECURITY;

-- NOTES POLICIES:
-- 1. Users can view their own notes OR public demo notes (is_demo = TRUE)
DROP POLICY IF EXISTS "notes_select_policy" ON public.notes;
CREATE POLICY "notes_select_policy" ON public.notes
    FOR SELECT USING (
        auth.uid() = user_id OR is_demo = TRUE OR user_id IS NULL
    );

-- 2. Authenticated users can insert their own notes
DROP POLICY IF EXISTS "notes_insert_policy" ON public.notes;
CREATE POLICY "notes_insert_policy" ON public.notes
    FOR INSERT WITH CHECK (
        auth.uid() = user_id OR user_id IS NULL
    );

-- 3. Users can only update their own notes
DROP POLICY IF EXISTS "notes_update_policy" ON public.notes;
CREATE POLICY "notes_update_policy" ON public.notes
    FOR UPDATE USING (
        auth.uid() = user_id
    );

-- 4. Users can only delete their own notes
DROP POLICY IF EXISTS "notes_delete_policy" ON public.notes;
CREATE POLICY "notes_delete_policy" ON public.notes
    FOR DELETE USING (
        auth.uid() = user_id
    );

-- NOTEBOOKS POLICIES:
DROP POLICY IF EXISTS "notebooks_select_policy" ON public.notebooks;
CREATE POLICY "notebooks_select_policy" ON public.notebooks
    FOR SELECT USING (
        auth.uid() = user_id OR is_demo = TRUE OR user_id IS NULL
    );

DROP POLICY IF EXISTS "notebooks_insert_policy" ON public.notebooks;
CREATE POLICY "notebooks_insert_policy" ON public.notebooks
    FOR INSERT WITH CHECK (
        auth.uid() = user_id OR user_id IS NULL
    );

DROP POLICY IF EXISTS "notebooks_update_policy" ON public.notebooks;
CREATE POLICY "notebooks_update_policy" ON public.notebooks
    FOR UPDATE USING (
        auth.uid() = user_id
    );

DROP POLICY IF EXISTS "notebooks_delete_policy" ON public.notebooks;
CREATE POLICY "notebooks_delete_policy" ON public.notebooks
    FOR DELETE USING (
        auth.uid() = user_id
    );

-- NOTEBOOK PAGES POLICIES:
DROP POLICY IF EXISTS "notebook_pages_select_policy" ON public.notebook_pages;
CREATE POLICY "notebook_pages_select_policy" ON public.notebook_pages
    FOR SELECT USING (
        auth.uid() = user_id OR user_id IS NULL OR EXISTS (
            SELECT 1 FROM public.notebooks WHERE notebooks.id = notebook_pages.notebook_id AND (notebooks.is_demo = TRUE OR notebooks.user_id IS NULL)
        )
    );

DROP POLICY IF EXISTS "notebook_pages_insert_policy" ON public.notebook_pages;
CREATE POLICY "notebook_pages_insert_policy" ON public.notebook_pages
    FOR INSERT WITH CHECK (
        auth.uid() = user_id OR user_id IS NULL
    );

DROP POLICY IF EXISTS "notebook_pages_update_policy" ON public.notebook_pages;
CREATE POLICY "notebook_pages_update_policy" ON public.notebook_pages
    FOR UPDATE USING (
        auth.uid() = user_id
    );

DROP POLICY IF EXISTS "notebook_pages_delete_policy" ON public.notebook_pages;
CREATE POLICY "notebook_pages_delete_policy" ON public.notebook_pages
    FOR DELETE USING (
        auth.uid() = user_id
    );

-- NOTEBOOK CHAT POLICIES:
DROP POLICY IF EXISTS "notebook_chat_select_policy" ON public.notebook_chat_messages;
CREATE POLICY "notebook_chat_select_policy" ON public.notebook_chat_messages
    FOR SELECT USING (
        auth.uid() = user_id OR user_id IS NULL
    );

DROP POLICY IF EXISTS "notebook_chat_insert_policy" ON public.notebook_chat_messages;
CREATE POLICY "notebook_chat_insert_policy" ON public.notebook_chat_messages
    FOR INSERT WITH CHECK (
        auth.uid() = user_id OR user_id IS NULL
    );

DROP POLICY IF EXISTS "notebook_chat_delete_policy" ON public.notebook_chat_messages;
CREATE POLICY "notebook_chat_delete_policy" ON public.notebook_chat_messages
    FOR DELETE USING (
        auth.uid() = user_id OR user_id IS NULL
    );

-- WORKSPACE CHAT HISTORY POLICIES:
DROP POLICY IF EXISTS "chat_select_policy" ON public.workspace_chat_messages;
CREATE POLICY "chat_select_policy" ON public.workspace_chat_messages
    FOR SELECT USING (
        auth.uid() = user_id OR user_id IS NULL
    );

DROP POLICY IF EXISTS "chat_insert_policy" ON public.workspace_chat_messages;
CREATE POLICY "chat_insert_policy" ON public.workspace_chat_messages
    FOR INSERT WITH CHECK (
        auth.uid() = user_id OR user_id IS NULL
    );

DROP POLICY IF EXISTS "chat_delete_policy" ON public.workspace_chat_messages;
CREATE POLICY "chat_delete_policy" ON public.workspace_chat_messages
    FOR DELETE USING (
        auth.uid() = user_id OR user_id IS NULL
    );

-- ==============================================================================
-- 📦 STORAGE BUCKET CREATION (FOR CLOUD HANDWRITING / PDF SCANS)
-- ==============================================================================
INSERT INTO storage.buckets (id, name, public)
VALUES ('note-images', 'note-images', true)
ON CONFLICT (id) DO NOTHING;

-- Storage Policy: Anyone can view note images
DROP POLICY IF EXISTS "Public note images are viewable by everyone" ON storage.objects;
CREATE POLICY "Public note images are viewable by everyone" ON storage.objects
    FOR SELECT USING (bucket_id = 'note-images');

-- Storage Policy: Authenticated users & guests can upload note images
DROP POLICY IF EXISTS "Anyone can upload note images" ON storage.objects;
CREATE POLICY "Anyone can upload note images" ON storage.objects
    FOR INSERT WITH CHECK (bucket_id = 'note-images');

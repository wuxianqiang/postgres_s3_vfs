CREATE TABLE IF NOT EXISTS vfs_files (
    id BIGSERIAL PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    path TEXT NOT NULL,
    bucket TEXT NOT NULL,
    object_key TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL,
    content_type TEXT NOT NULL DEFAULT 'text/plain; charset=utf-8',
    size BIGINT NOT NULL DEFAULT 0,
    etag TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_vfs_files_tenant_path UNIQUE (tenant_id, path)
);

CREATE INDEX IF NOT EXISTS idx_vfs_files_tenant_path
    ON vfs_files (tenant_id, path);
CREATE INDEX IF NOT EXISTS idx_vfs_files_tenant_prefix
    ON vfs_files (tenant_id, path text_pattern_ops);

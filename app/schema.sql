CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    line_message_id TEXT NOT NULL UNIQUE,
    group_id TEXT NOT NULL,
    user_id TEXT,
    message_type TEXT NOT NULL CHECK (
        message_type IN ('text', 'image', 'video', 'file')
    ),
    text_content TEXT,
    file_name TEXT,
    file_path TEXT,
    mime_type TEXT,
    file_size INTEGER,
    content_sha256 TEXT,
    line_timestamp INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_messages_group_time
ON messages (group_id, line_timestamp);

CREATE TABLE IF NOT EXISTS names (
    kind TEXT NOT NULL CHECK (kind IN ('group', 'user')),
    line_id TEXT NOT NULL,
    line_name TEXT,
    custom_name TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (kind, line_id)
);

CREATE TABLE IF NOT EXISTS approved_photos (
    message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    archived_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS photo_annotations (
    message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    tags_json TEXT NOT NULL DEFAULT '[]',
    note TEXT NOT NULL DEFAULT '',
    human_tags_override INTEGER NOT NULL DEFAULT 0,
    ai_tags_json TEXT NOT NULL DEFAULT '[]',
    ai_status TEXT NOT NULL DEFAULT 'pending' CHECK (ai_status IN ('pending', 'success', 'failed')),
    ai_model TEXT,
    ai_error TEXT,
    ai_updated_at TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);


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


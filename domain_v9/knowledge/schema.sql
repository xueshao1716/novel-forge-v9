CREATE TABLE IF NOT EXISTS characters (
    name TEXT PRIMARY KEY,
    first_chapter INTEGER,
    last_seen_chapter INTEGER,
    soul_json TEXT,
    status TEXT DEFAULT 'alive'
);

CREATE TABLE IF NOT EXISTS foreshadowings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    planted_chapter INTEGER NOT NULL,
    description TEXT NOT NULL,
    paid_off_chapter INTEGER,
    status TEXT DEFAULT 'open'
);

CREATE TABLE IF NOT EXISTS timeline (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chapter INTEGER NOT NULL,
    event TEXT NOT NULL,
    in_story_time TEXT,
    location TEXT,
    character_ids TEXT
);

CREATE TABLE IF NOT EXISTS relationships (
    a TEXT NOT NULL,
    b TEXT NOT NULL,
    kind TEXT NOT NULL,
    since_chapter INTEGER,
    notes TEXT DEFAULT '',
    PRIMARY KEY(a, b, kind)
);

CREATE INDEX IF NOT EXISTS idx_char_last ON characters(last_seen_chapter);
CREATE INDEX IF NOT EXISTS idx_fore_status ON foreshadowings(status);
CREATE INDEX IF NOT EXISTS idx_time_chap ON timeline(chapter);

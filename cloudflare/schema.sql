CREATE TABLE IF NOT EXISTS polls (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  polled_at TEXT NOT NULL,
  poll_date TEXT NOT NULL,
  count INTEGER NOT NULL,
  buses_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_polls_date ON polls(poll_date, id);

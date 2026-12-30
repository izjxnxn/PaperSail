"""Durable per-paper job stages: a failed attachment never requires another cloud parse."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path


ACTIVE = ("queued", "upload", "parsing", "download", "build", "attach", "export")
CLOUD = ("upload", "parsing")
# Only these summary/translation stages can be picked up by a worker.
TASK_STAGES_SQL = "('queued','attach','export')"
STATES = {
    "queued": "排队中", "upload": "上传 PDF", "parsing": "云端解析",
    "download": "下载结果", "build": "生成 Markdown", "attach": "添加到 Zotero",
    "export": "保存副本", "done": "已完成", "failed": "失败，待重试",
}
FIELDS = {"stage", "resume_stage", "batch_id", "parts", "markdown", "md_name", "result_key",
          "source_sha", "exported", "waits", "attach_mode",
          "pdf_key", "pdf_name", "title", "creator", "error", "progress", "attempts", "next_try"}


class Store:
    def __init__(self, path: Path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS jobs (
                    key TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', creator TEXT NOT NULL DEFAULT '',
                    pdf_key TEXT NOT NULL DEFAULT '', pdf_name TEXT NOT NULL DEFAULT '',
                    md_name TEXT NOT NULL DEFAULT '', options TEXT NOT NULL DEFAULT '{}',
                    stage TEXT NOT NULL DEFAULT 'queued', resume_stage TEXT NOT NULL DEFAULT 'queued',
                    batch_id TEXT NOT NULL DEFAULT '', parts TEXT NOT NULL DEFAULT '[]',
                    markdown TEXT NOT NULL DEFAULT '', result_key TEXT NOT NULL DEFAULT '',
                    replace_key TEXT NOT NULL DEFAULT '', legacy_path TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '', progress TEXT NOT NULL DEFAULT '',
                    attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0,
                    created REAL NOT NULL, updated REAL NOT NULL
                );
                -- Papers the user ticked for conversion; anything not listed is unticked.
                CREATE TABLE IF NOT EXISTS selections (key TEXT PRIMARY KEY, enabled INTEGER NOT NULL);
                -- AI summary cards: queued -> attach (file written) -> done; failed keeps resume_stage.
                CREATE TABLE IF NOT EXISTS summaries (
                    key TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '',
                    stage TEXT NOT NULL DEFAULT 'queued', resume_stage TEXT NOT NULL DEFAULT 'queued',
                    file TEXT NOT NULL DEFAULT '', result_key TEXT NOT NULL DEFAULT '', note_key TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '', card TEXT NOT NULL DEFAULT '{}', meta TEXT NOT NULL DEFAULT '{}',
                    error TEXT NOT NULL DEFAULT '', progress TEXT NOT NULL DEFAULT '',
                    attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0,
                    created REAL NOT NULL, updated REAL NOT NULL
                );
                -- A re-read is a separate candidate. The last published row stays usable until verified.
                CREATE TABLE IF NOT EXISTS summary_previous AS SELECT * FROM summaries WHERE 0;
                CREATE UNIQUE INDEX IF NOT EXISTS previous_paper ON summary_previous(key);
                -- Old local drafts are historical data, never pending Zotero writes.
                CREATE TABLE IF NOT EXISTS summary_archive AS SELECT * FROM summaries WHERE 0;
                -- Bilingual PDFs (translation left, original right): queued (engine runs) -> attach -> done.
                CREATE TABLE IF NOT EXISTS translations (
                    key TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '',
                    stage TEXT NOT NULL DEFAULT 'queued', resume_stage TEXT NOT NULL DEFAULT 'queued',
                    file TEXT NOT NULL DEFAULT '', mono TEXT NOT NULL DEFAULT '', result_key TEXT NOT NULL DEFAULT '',
                    meta TEXT NOT NULL DEFAULT '{}', error TEXT NOT NULL DEFAULT '', progress TEXT NOT NULL DEFAULT '',
                    attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0,
                    created REAL NOT NULL, updated REAL NOT NULL
                );
                -- Collection reviews: the model's JSON, the papers it covered and the files written for it.
                CREATE TABLE IF NOT EXISTS research (
                    key TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', path TEXT NOT NULL DEFAULT '',
                    fingerprint TEXT NOT NULL DEFAULT '', report TEXT NOT NULL DEFAULT '{}', papers TEXT NOT NULL DEFAULT '[]',
                    info TEXT NOT NULL DEFAULT '{}', files TEXT NOT NULL DEFAULT '{}', model TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', generated REAL NOT NULL DEFAULT 0,
                    updated REAL NOT NULL DEFAULT 0
                );
                -- New-paper tracking per collection: recent runs, papers already reviewed, Semantic Scholar cache.
                CREATE TABLE IF NOT EXISTS tracking (
                    key TEXT PRIMARY KEY, runs TEXT NOT NULL DEFAULT '[]', seen TEXT NOT NULL DEFAULT '[]',
                    cache TEXT NOT NULL DEFAULT '{}', last_run REAL NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT ''
                );
                -- OpenAlex lookups of library papers by DOI (id and reference list), shared by all collections.
                CREATE TABLE IF NOT EXISTS scholar_cache (id TEXT PRIMARY KEY, data TEXT NOT NULL, updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS kv (name TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS summary_queue ON summaries(stage,next_try,created);
                CREATE INDEX IF NOT EXISTS translation_queue ON translations(stage,next_try,created);
                CREATE INDEX IF NOT EXISTS conversion_queue ON jobs(stage,next_try,created);
                CREATE TABLE IF NOT EXISTS mineru_batches (
                    batch_id TEXT PRIMARY KEY, created REAL NOT NULL, last_poll REAL NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS mineru_parts (
                    job_key TEXT NOT NULL, ordinal INTEGER NOT NULL, batch_id TEXT NOT NULL,
                    data_id TEXT NOT NULL UNIQUE, data TEXT NOT NULL, PRIMARY KEY(job_key,ordinal));
                CREATE INDEX IF NOT EXISTS batch_members ON mineru_parts(batch_id);
            """)
            columns = {r["name"] for r in self.db.execute("PRAGMA table_info(jobs)")}
            for name in ("source_sha", "exported", "attach_mode", "waits"):
                if name not in columns:
                    definition = "INTEGER NOT NULL DEFAULT 0" if name == "waits" else "TEXT NOT NULL DEFAULT ''"
                    self.db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {definition}")
        self.index_lock = threading.Lock()

    def statuses(self, table: str, keys) -> dict[str, dict]:
        """Small, scoped rows for the UI. Never decode every card, upload URL or translation report."""
        fields = {
            "jobs": "markdown,pdf_key,exported",
            "summaries": "file,note_key,json_extract(meta,'$.summary_path') AS summary_path,"
                         "json_extract(meta,'$.english_key') AS english_key,json_extract(meta,'$.english_path') AS english_path,"
                         "json_extract(meta,'$.refresh.key') AS refresh_key",
            "translations": "file,json_extract(meta,'$.warnings') AS warnings,json_extract(meta,'$.preview') AS preview",
        }[table]
        keys = list(keys)
        result = {}
        with self.lock:
            for start in range(0, len(keys), 400):
                batch = keys[start:start+400]
                sql = f"SELECT key,stage,resume_stage,error,progress,result_key,updated,{fields} FROM {table} " \
                      f"WHERE key IN ({','.join('?' for _ in batch)})"
                for row in self.db.execute(sql, batch):
                    entry = dict(row)
                    if table == "translations" and entry["warnings"]:
                        entry["warnings"] = json.loads(entry["warnings"])
                    result[row["key"]] = entry
        return result

    def has_pending_tasks(self, *tables: str) -> bool:
        """Include delayed retries and off-peak work, but not history or manual review."""
        with self.lock:
            for table in tables:
                if table not in ("summaries", "translations"):
                    raise ValueError(table)
                if self.db.execute(f"SELECT 1 FROM {table} WHERE stage IN {TASK_STAGES_SQL} LIMIT 1").fetchone():
                    return True
        return False

    def next_task(self, table: str, *, exclude=(), allow_queued=True) -> dict | None:
        if table not in ("summaries", "translations"):
            raise ValueError(table)
        stages = TASK_STAGES_SQL if allow_queued else "('attach','export')"
        skip = " AND key NOT IN (" + ",".join("?" for _ in exclude) + ")" if exclude else ""
        with self.lock:
            row = self.db.execute(f"SELECT * FROM {table} WHERE stage IN {stages} AND next_try<=?{skip} "
                                  "ORDER BY CASE stage WHEN 'queued' THEN 1 ELSE 0 END,created LIMIT 1",
                                  (time.time(), *exclude)).fetchone()
        if not row:
            return None
        job = dict(row)
        for name in ("card", "meta"):
            if name in job:
                job[name] = json.loads(job[name])
        return job

    def summary_active(self, key, created):
        with self.lock:
            return self.db.execute("SELECT 1 FROM summaries WHERE key=? AND created=? AND stage='queued'",
                                   (key, created)).fetchone() is not None

    def update(self, key: str, **values) -> None:
        with self.lock, self.db:
            self._update(key, values)

    def _update(self, key, values):
        if not values.keys() <= FIELDS:
            raise ValueError("Invalid job fields")
        if "parts" in values:
            parts = values.pop("parts")
            if isinstance(parts, str):
                parts = json.loads(parts)
            self.db.execute("DELETE FROM mineru_parts WHERE job_key=?", (key,))
            # Old, already-submitted v2.8.14 jobs keep their original JSON representation.
            if parts and "first" in parts[0]:
                self.db.executemany("INSERT INTO mineru_parts VALUES(?,?,?,?,?)", (
                    (key, i, part["batch_id"], part["data_id"], json.dumps(part, ensure_ascii=False))
                    for i, part in enumerate(parts)))
                values["parts"] = "[]"
            else:
                values["parts"] = json.dumps(parts, ensure_ascii=False)
        values["updated"] = time.time()
        self.db.execute("UPDATE jobs SET " + ",".join(name + "=?" for name in values) + " WHERE key=?",
                        [*values.values(), key])

    def record_batch(self, batch, created, jobs):
        # Publish all mappings atomically before any PUT can start.
        with self.lock, self.db:
            self.db.execute("INSERT INTO mineru_batches(batch_id,created) VALUES (?,?)", (batch, created))
            for job in jobs:
                self._update(job["key"], dict(batch_id=batch, parts=job["parts"], next_try=0,
                                               progress="已申请上传链接", error=""))

    def polled(self, batch):
        with self.lock, self.db:
            self.db.execute("UPDATE mineru_batches SET last_poll=? WHERE batch_id=?", (time.time(), batch))

    def last_batch(self):
        with self.lock:
            row = self.db.execute("SELECT batch_id FROM jobs WHERE batch_id<>'' ORDER BY updated DESC LIMIT 1").fetchone()
            return row[0] if row else ""

    def _row(self, row) -> dict:
        job = dict(row)
        job["parts"] = json.loads(job["parts"] or "[]")
        if not job["parts"]:
            job["parts"] = [json.loads(r[0]) for r in self.db.execute(
                "SELECT data FROM mineru_parts WHERE job_key=? ORDER BY ordinal", (job["key"],))]
        job["options"] = json.loads(job["options"] or "{}")
        return job

    def runnable(self, permitted):
        with self.lock:
            rows = self.db.execute("SELECT key,stage,next_try,created FROM jobs WHERE stage NOT IN ('done','failed')")
            return [dict(r) for r in rows if r["key"] in permitted]

    def mark_card_removed(self, key, result_key, before):
        with self.lock, self.db:
            return self.db.execute("UPDATE summaries SET stage='removed', updated=? WHERE key=? AND result_key=? "
                                   "AND stage='done' AND updated<?", (time.time(), key, result_key, before)).rowcount

    def jobs(self) -> dict[str, dict]:
        with self.lock:
            return {row["key"]: self._row(row) for row in self.db.execute("SELECT * FROM jobs ORDER BY created")}

    def job(self, key: str) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT * FROM jobs WHERE key=?", (key,)).fetchone()
            return self._row(row) if row else None

    def enqueue(self, paper: dict, options: dict) -> bool:
        """Create a job for a paper unless one already exists. Returns True when created."""
        now = time.time()
        with self.lock, self.db:
            cursor = self.db.execute(
                """INSERT OR IGNORE INTO jobs (key,title,creator,pdf_key,pdf_name,md_name,options,created,updated)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (paper["key"], paper["title"], paper.get("creator", ""), paper.get("pdf_key", ""), paper.get("pdf_name", ""),
                 paper.get("md_name", ""), json.dumps(options, sort_keys=True), now, now))
            return cursor.rowcount == 1

    def refresh(self, paper: dict) -> None:
        """Keep display fields of not-yet-submitted jobs in step with Zotero."""
        with self.lock, self.db:
            self.db.execute("UPDATE jobs SET title=?,creator=?,md_name=?,pdf_key=?,pdf_name=? WHERE key=? AND stage='queued'",
                            (paper["title"], paper.get("creator", ""), paper.get("md_name", ""),
                             paper.get("pdf_key", ""), paper.get("pdf_name", ""), paper["key"]))
            self.db.execute("UPDATE jobs SET title=?,creator=? WHERE key=?",
                            (paper["title"], paper.get("creator", ""), paper["key"]))

    def remove(self, key: str) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM mineru_parts WHERE job_key=?", (key,))
            self.db.execute("DELETE FROM jobs WHERE key=?", (key,))

    def selected(self, key: str) -> bool:
        with self.lock:
            row = self.db.execute("SELECT enabled FROM selections WHERE key=?", (key,)).fetchone()
        return bool(row and row[0])

    def set_selected(self, key: str, enabled: bool) -> None:
        self.set_choices([key], enabled)

    def set_choices(self, keys, enabled: bool) -> None:
        with self.lock, self.db:
            self.db.executemany("INSERT OR REPLACE INTO selections VALUES (?,?)",
                                ((key, int(enabled)) for key in keys))

    def paper_choices(self, keys):
        """Fetch only the current scope, without a pair of SQL statements per paper."""
        checked, sources = set(), {}
        with self.lock:
            for start in range(0, len(keys), 400):
                group = keys[start:start+400]
                places = ",".join("?" for _ in group)
                checked.update(r[0] for r in self.db.execute(
                    f"SELECT key FROM selections WHERE enabled AND key IN ({places})", group))
                sources.update((name[4:], value) for name, value in self.db.execute(
                    f"SELECT name,value FROM kv WHERE name IN ({places})", ["pdf:" + k for k in group]))
        return checked, sources

    def change_count(self):
        with self.lock:
            return self.db.total_changes

    def retry_failed(self, table: str, keys, *, approval=None) -> set[str]:
        if table not in ("jobs", "summaries", "translations"):
            raise ValueError(table)
        restored = set()
        with self.lock, self.db:
            for key in keys:
                cursor = self.db.execute(f"UPDATE {table} SET stage=resume_stage,error='',attempts=0,next_try=0,updated=? "
                                         "WHERE key=? AND stage='failed' AND key IN "
                                         "(SELECT key FROM selections WHERE enabled=1)", (time.time(), key))
                if cursor.rowcount:
                    if table in ("summaries", "translations") and approval:
                        new_meta = dict(approval)
                        if table == "summaries":
                            raw = self.db.execute("SELECT meta FROM summaries WHERE key=?", (key,)).fetchone()[0]
                            if refresh := json.loads(raw).get("refresh"):
                                new_meta["refresh"] = refresh
                        self.db.execute(f"UPDATE {table} SET meta=? WHERE key=? AND stage='queued'",
                                        (json.dumps(new_meta), key))
                    restored.add(key)
        return restored

    # ------------------------------------------------------------------ AI summaries
    def enqueue_summary(self, key: str, title: str, *, again: bool = False, meta=None) -> bool:
        """Queue a summary unless one is queued or running (or done, unless `again`: its card was deleted)."""
        now = time.time()
        with self.lock, self.db:
            row = self.db.execute("SELECT stage,resume_stage,json_extract(meta,'$.refresh.key') AS refresh_key "
                                  "FROM summaries WHERE key=?", (key,)).fetchone()
            if row and row["stage"] == "failed" and row["resume_stage"] in ("attach", "export"):
                # A changed source or edited old card invalidates the draft. Allow a new, reviewed request.
                if row["resume_stage"] == "export" or not row["refresh_key"] or not (meta or {}).get("refresh"):
                    return False
            if row and (row["stage"] in ("queued", "review", "attach", "export") or (row["stage"] == "done" and not again)):
                return False
            if (meta or {}).get("refresh"):
                self.db.execute("INSERT OR REPLACE INTO summary_previous SELECT * FROM summaries "
                                "WHERE key=? AND stage='done'", (key,))
            elif self.db.execute("SELECT 1 FROM summary_previous WHERE key=?", (key,)).fetchone():
                return False
            self.db.execute("INSERT OR REPLACE INTO summaries (key,title,created,updated,meta) VALUES (?,?,?,?,?)",
                            (key, title, now, now, json.dumps(meta or {})))
            return True

    def active_summaries(self):
        """Use the old revision until the bridge has returned a verified new attachment."""
        with self.lock:
            rows = self.db.execute("SELECT * FROM summaries WHERE stage IN ('done','export') "
                                   "OR (stage='failed' AND resume_stage='export') "
                                   "UNION ALL SELECT * FROM summary_previous").fetchall()
        return self._summary_rows(rows)

    def archive_old_review(self, key, before):
        """Only retire the old task if it has not changed since this scan started."""
        with self.lock, self.db:
            archived = self.db.execute("INSERT INTO summary_archive SELECT * FROM summaries "
                                       "WHERE key=? AND stage='review' AND updated<?", (key, before))
            if not archived.rowcount:
                return False
            self.db.execute("DELETE FROM summaries WHERE key=?", (key,))
            self.db.execute("INSERT INTO summaries SELECT * FROM summary_previous WHERE key=?", (key,))
            self.db.execute("DELETE FROM summary_previous WHERE key=?", (key,))
            return True

    def summaries(self) -> dict[str, dict]:
        with self.lock:
            rows = self.db.execute("SELECT * FROM summaries ORDER BY created").fetchall()
        return self._summary_rows(rows)

    @staticmethod
    def _summary_rows(rows):
        result = {}
        for row in rows:
            entry = dict(row)
            entry["card"] = json.loads(entry["card"] or "{}")
            entry["meta"] = json.loads(entry["meta"] or "{}")
            result[entry["key"]] = entry
        return result

    def update_summary(self, key: str, **values) -> None:
        allowed = {"stage", "resume_stage", "file", "result_key", "note_key", "model", "card", "meta",
                   "error", "progress", "attempts", "next_try", "title"}
        if not values.keys() <= allowed:
            raise ValueError("Invalid summary fields")
        for name in ("card", "meta"):
            if name in values and not isinstance(values[name], str):
                values[name] = json.dumps(values[name], ensure_ascii=False)
        values["updated"] = time.time()
        with self.lock, self.db:
            self.db.execute("UPDATE summaries SET " + ",".join(name + "=?" for name in values) + " WHERE key=?",
                            [*values.values(), key])
            if values.get("stage") in ("export", "done"):
                self.db.execute("DELETE FROM summary_previous WHERE key=?", (key,))

    def remove_summary(self, key: str) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM summaries WHERE key=?", (key,))
            self.db.execute("DELETE FROM summary_previous WHERE key=?", (key,))

    def pause_member_queue(self, table, destination, *, active=()):
        """Keep unstarted work for explicit retry with the original source and task metadata."""
        if table not in ("summaries", "translations"):
            raise ValueError(table)
        skip = " AND key NOT IN (" + ",".join("?" for _ in active) + ")" if active else ""
        with self.lock, self.db:
            return self.db.execute(
                f"UPDATE {table} SET stage='failed',resume_stage='queued',error=?,updated=? "
                "WHERE stage='queued' AND json_extract(meta,'$.destination')=json(?)" + skip,
                ("Kimi Code 会员任务已暂停。请检查权限和额度后勾选并点击“重试失败”。",
                 time.time(), json.dumps(destination, ensure_ascii=False), *active)).rowcount

    def queued_summaries(self):
        with self.lock:
            return dict(self.db.execute("SELECT key,title FROM summaries WHERE stage='queued'"))

    def cancel_summaries(self, keep=()) -> int:
        """Drop waiting summaries while preserving any in-flight reads selected by the caller."""
        if isinstance(keep, str):
            keep = (keep,)
        skip = " AND key NOT IN (" + ",".join("?" for _ in keep) + ")" if keep else ""
        with self.lock, self.db:
            count = self.db.execute("DELETE FROM summaries WHERE stage='queued'" + skip, tuple(keep)).rowcount
            self.db.execute("INSERT OR IGNORE INTO summaries SELECT * FROM summary_previous")
            self.db.execute("DELETE FROM summary_previous WHERE key IN (SELECT key FROM summaries WHERE stage='done')")
            return count

    # ------------------------------------------------------------------ bilingual PDFs
    def enqueue_translation(self, key: str, title: str, *, meta=None) -> bool:
        """Queue a translation unless one is queued or being attached (a finished one is redone: its PDF was deleted)."""
        now = time.time()
        with self.lock, self.db:
            row = self.db.execute("SELECT stage,resume_stage FROM translations WHERE key=?", (key,)).fetchone()
            if row and row["stage"] == "failed" and row["resume_stage"] == "attach":
                return False
            if row and row["stage"] in ("queued", "attach", "export"):
                return False
            self.db.execute("INSERT OR REPLACE INTO translations (key,title,created,updated,meta) VALUES (?,?,?,?,?)",
                            (key, title, now, now, json.dumps(meta or {})))
            return True

    def translation_meta(self, key: str) -> dict:
        with self.lock:
            row = self.db.execute("SELECT meta FROM translations WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else {}

    def translations(self) -> dict[str, dict]:
        with self.lock:
            rows = self.db.execute("SELECT * FROM translations ORDER BY created").fetchall()
        result = {}
        for row in rows:
            entry = dict(row)
            entry["meta"] = json.loads(entry["meta"] or "{}")
            result[entry["key"]] = entry
        return result

    def update_translation(self, key: str, **values) -> None:
        allowed = {"stage", "resume_stage", "file", "mono", "result_key", "meta", "error", "progress", "attempts",
                   "next_try", "title"}
        if not values.keys() <= allowed:
            raise ValueError("Invalid translation fields")
        if "meta" in values and not isinstance(values["meta"], str):
            values["meta"] = json.dumps(values["meta"], ensure_ascii=False)
        values["updated"] = time.time()
        with self.lock, self.db:
            self.db.execute("UPDATE translations SET " + ",".join(name + "=?" for name in values) + " WHERE key=?",
                            [*values.values(), key])

    def remove_translation(self, key: str) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM translations WHERE key=?", (key,))

    def cancel_translations(self) -> int:
        """Drop queued translations, including the one the engine is working on (it is stopped)."""
        with self.lock, self.db:
            return self.db.execute("DELETE FROM translations WHERE stage='queued'").rowcount

    # ------------------------------------------------------------------ research reviews and tracking
    JSON_FIELDS = {"report", "papers", "info", "files", "runs", "seen", "cache"}

    def _decode(self, row) -> dict:
        entry = dict(row)
        for name in self.JSON_FIELDS & entry.keys():
            entry[name] = json.loads(entry[name] or ("[]" if name in ("papers", "runs", "seen") else "{}"))
        return entry

    def research(self) -> dict[str, dict]:
        with self.lock:
            return {row["key"]: self._decode(row) for row in self.db.execute("SELECT * FROM research")}

    def save_research(self, key: str, **values) -> None:
        allowed = {"name", "path", "fingerprint", "report", "papers", "info", "files", "model", "status", "error", "generated"}
        if not values.keys() <= allowed:
            raise ValueError("Invalid research fields")
        for name in self.JSON_FIELDS & values.keys():
            if not isinstance(values[name], str):
                values[name] = json.dumps(values[name], ensure_ascii=False)
        values["updated"] = time.time()
        with self.lock, self.db:
            self.db.execute("INSERT OR IGNORE INTO research (key) VALUES (?)", (key,))
            self.db.execute("UPDATE research SET " + ",".join(name + "=?" for name in values) + " WHERE key=?",
                            [*values.values(), key])

    def tracking(self, key: str) -> dict:
        with self.lock:
            row = self.db.execute("SELECT * FROM tracking WHERE key=?", (key,)).fetchone()
        return self._decode(row) if row else {"key": key, "runs": [], "seen": [], "cache": {}, "last_run": 0, "error": ""}

    def save_tracking(self, key: str, **values) -> None:
        if not values.keys() <= {"runs", "seen", "cache", "last_run", "error"}:
            raise ValueError("Invalid tracking fields")
        for name in self.JSON_FIELDS & values.keys():
            if not isinstance(values[name], str):
                values[name] = json.dumps(values[name], ensure_ascii=False)
        with self.lock, self.db:
            self.db.execute("INSERT OR IGNORE INTO tracking (key) VALUES (?)", (key,))
            self.db.execute("UPDATE tracking SET " + ",".join(name + "=?" for name in values) + " WHERE key=?",
                            [*values.values(), key])

    def cached(self, key: str, max_age: float) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT data, updated FROM scholar_cache WHERE id=?", (key,)).fetchone()
        return json.loads(row["data"]) if row and time.time() - row["updated"] <= max_age else None

    def cache(self, key: str, data: dict) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO scholar_cache VALUES (?,?,?)", (key, json.dumps(data), time.time()))

    def get_value(self, name: str, default: str = "") -> str:
        with self.lock:
            row = self.db.execute("SELECT value FROM kv WHERE name=?", (name,)).fetchone()
        return row["value"] if row else default

    def set_value(self, name: str, value) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (name, str(value)))

    def close(self) -> None:
        with self.lock:
            self.db.close()

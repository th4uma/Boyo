from __future__ import annotations

import json
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS albums (
 path TEXT PRIMARY KEY, scanned REAL, complete INTEGER NOT NULL DEFAULT 0,
 errors TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS assets (
 id INTEGER PRIMARY KEY, album TEXT NOT NULL, path TEXT UNIQUE NOT NULL,
 stem TEXT NOT NULL, role TEXT NOT NULL, logical_key TEXT NOT NULL,
 size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
 protected INTEGER NOT NULL DEFAULT 0, present INTEGER NOT NULL DEFAULT 1,
 decision TEXT NOT NULL DEFAULT 'pending', metadata TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS assets_album ON assets(album,present);
CREATE TABLE IF NOT EXISTS aliases (path TEXT PRIMARY KEY, logical_key TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS features (
 path TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER, version TEXT, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS digests (
 path TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER, sha256 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
 asset_id INTEGER PRIMARY KEY, context TEXT NOT NULL, decision TEXT NOT NULL,
 updated REAL NOT NULL, FOREIGN KEY(asset_id) REFERENCES assets(id)
);
CREATE TABLE IF NOT EXISTS decision_digests (
 asset_id INTEGER PRIMARY KEY, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
 sha256 TEXT NOT NULL, FOREIGN KEY(asset_id) REFERENCES assets(id)
);
CREATE TABLE IF NOT EXISTS feedback (
 asset_id INTEGER PRIMARY KEY, context TEXT NOT NULL, decision TEXT NOT NULL,
 source TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
 updated REAL NOT NULL, FOREIGN KEY(asset_id) REFERENCES assets(id)
);
CREATE TABLE IF NOT EXISTS feedback_events (
 id INTEGER PRIMARY KEY, asset_id INTEGER NOT NULL, context TEXT NOT NULL,
 previous_decision TEXT NOT NULL, decision TEXT NOT NULL, source TEXT NOT NULL,
 size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS feedback_events_source ON feedback_events(source,id);
CREATE TABLE IF NOT EXISTS learning_state (key TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS embeddings (
 cache_key TEXT PRIMARY KEY, version TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS groups (
 id TEXT PRIMARY KEY, album TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS analysis_runs (album TEXT PRIMARY KEY, signature TEXT NOT NULL, summary TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pair_matches (
 album TEXT NOT NULL, cache_key TEXT PRIMARY KEY, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS pair_matches_album ON pair_matches(album);
CREATE TABLE IF NOT EXISTS quality_cache (
 path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
 version TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS quality_runs (
 album TEXT PRIMARY KEY, signature TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plans (
 id TEXT PRIMARY KEY, album TEXT NOT NULL, kind TEXT NOT NULL,
 created REAL NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS journal (
 id INTEGER PRIMARY KEY, plan_id TEXT NOT NULL, seq INTEGER NOT NULL,
 src TEXT NOT NULL, dst TEXT NOT NULL, action TEXT NOT NULL,
 sha256 TEXT NOT NULL, state TEXT NOT NULL, error TEXT,
 UNIQUE(plan_id,seq)
);
CREATE TABLE IF NOT EXISTS photo_sets (
 id TEXT PRIMARY KEY, album TEXT NOT NULL, name TEXT NOT NULL,
 created REAL NOT NULL, status TEXT NOT NULL DEFAULT '草稿'
);
CREATE TABLE IF NOT EXISTS set_items (
 set_id TEXT NOT NULL, slot INTEGER NOT NULL, asset_id INTEGER NOT NULL,
 logical_key TEXT NOT NULL UNIQUE, locked INTEGER NOT NULL DEFAULT 0,
 content_hash TEXT UNIQUE,
 PRIMARY KEY(set_id,slot), FOREIGN KEY(set_id) REFERENCES photo_sets(id) ON DELETE CASCADE,
 FOREIGN KEY(asset_id) REFERENCES assets(id)
);
CREATE TABLE IF NOT EXISTS set_options (
 set_id TEXT PRIMARY KEY, requested INTEGER NOT NULL DEFAULT 9,
 second_cover INTEGER NOT NULL DEFAULT 0,
 FOREIGN KEY(set_id) REFERENCES photo_sets(id) ON DELETE CASCADE
);
"""


SCHEMA_VERSION = 2

STALE_DECISION = '照片已变化，未保存本次决定'

def decision_identity(asset):
    return tuple(asset[k] for k in ('album','path','size','mtime_ns'))

def decision_version(asset):
    return (*decision_identity(asset),asset.get('_sha256'))

def decision_content(root, decisions, versions, store=None):
    # Read only the files the user marks for physical removal, outside the DB
    # write lock. An existing view digest detects a same-size/time replacement.
    from .fs import checked,sha256
    hashes={}
    for aid,state in decisions.items():
        version=versions.get(aid)
        if version is None:raise ValueError(STALE_DECISION)
        if state!='delete' and not (len(version)>4 and version[4]):continue
        _,relative,size,mtime=version[:4]
        path=checked(root,relative,True)
        before=path.stat()
        if (before.st_size,before.st_mtime_ns)!=(size,mtime):raise ValueError(STALE_DECISION)
        digest=sha256(path)
        after=path.stat()
        if (after.st_size,after.st_mtime_ns)!=(size,mtime):raise ValueError(STALE_DECISION)
        if len(version)>4 and version[4] and version[4]!=digest:
            if store is not None:store.record_content_replacement(aid,version,digest,path)
            raise ValueError(STALE_DECISION)
        hashes[aid]=digest
    return hashes


class Store:
    def __init__(self, path: Path, *, regenerable=False):
        self.path = Path(path)
        self.regenerable=regenerable
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise ValueError('数据库版本高于此软件版本，请使用原新版，不会覆盖数据。')
            if version < SCHEMA_VERSION:
                existing = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
                if existing:
                    # Preserve the pre-versioned database (including WAL state)
                    # before assigning a schema version or adding tables.
                    backup = self.path.parent/'backups'/f'{self.path.stem}-before-schema-{SCHEMA_VERSION}.sqlite3'
                    if not backup.exists(): self._backup_connection(db, backup)
                    reference = sqlite3.connect(':memory:')
                    try:
                        reference.executescript(SCHEMA)
                        expected = {r[0] for r in reference.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                        for table in existing & expected:
                            columns = {r[1] for r in db.execute(f'PRAGMA table_info("{table}")')}
                            required = {r[1] for r in reference.execute(f'PRAGMA table_info("{table}")')}
                            if not required <= columns:
                                raise ValueError('旧数据库结构不兼容，已保留迁移前备份，未修改数据。')
                    finally: reference.close()
                db.executescript(f"BEGIN IMMEDIATE;\n{SCHEMA}\nPRAGMA user_version={SCHEMA_VERSION};\nCOMMIT;")
            db.execute("PRAGMA journal_mode=WAL")

    @staticmethod
    def _backup_connection(db, destination):
        from .fs import rename_no_replace
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists(): raise FileExistsError(str(destination))
        with tempfile.NamedTemporaryFile(prefix='backup-', suffix='.sqlite3.tmp', dir=destination.parent, delete=False) as stream:
            temporary = Path(stream.name)
        try:
            target = sqlite3.connect(temporary)
            try:
                db.backup(target)
                if target.execute('PRAGMA quick_check').fetchone()[0]!='ok':
                    raise ValueError('数据库备份校验失败')
            finally: target.close()
            rename_no_replace(temporary,destination)
        finally: temporary.unlink(missing_ok=True)

    def backup_to(self, destination):
        """Create a consistent, checked snapshot without overwriting a backup."""
        destination = Path(destination)
        if destination.resolve() == self.path.resolve(): raise ValueError('备份不能覆盖原数据库')
        with self.connect() as db: self._backup_connection(db, destination)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        if self.regenerable:
            # Only the isolated learner uses this connection policy for caches
            # and derived models. User decisions and move journals retain FULL.
            db.execute('PRAGMA synchronous=NORMAL')
            db.execute('PRAGMA busy_timeout=100')
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def rows(self, sql, params=()):
        with self.connect() as db:
            rows = [dict(r) for r in db.execute(sql, params).fetchall()]
        # A library binding retains its database filename when relocated. Tag
        # complete asset records, including selection and learning projections.
        for row in rows:
            if {'id','album','path','role','size','mtime_ns','logical_key'} <= row.keys():
                row['_library_id'] = self.path.name.casefold()
        return rows

    def one(self, sql, params=()):
        rows = self.rows(sql, params)
        return rows[0] if rows else None

    def execute(self, sql, params=()):
        with self.connect() as db:
            return db.execute(sql, params).lastrowid

    def analysis_summary(self, album):
        return self.one('SELECT summary FROM analysis_runs WHERE album=?', (album,))

    def journal_page(self, album, limit):
        with self.connect() as db:
            totals = {row['action']: row['n'] for row in db.execute(
                'SELECT j.action,COUNT(*) AS n FROM journal j JOIN plans p ON p.id=j.plan_id WHERE p.album=? GROUP BY j.action', (album,))}
            rows = [dict(row) for row in db.execute(
                'SELECT j.* FROM journal j JOIN plans p ON p.id=j.plan_id WHERE p.album=? ORDER BY j.id DESC LIMIT ?', (album, limit))]
        return totals, rows

    def has_interrupted_operations(self, album):
        return bool(self.one("""SELECT p.id FROM plans p WHERE p.album=?
            AND (p.state='running' OR EXISTS (SELECT 1 FROM journal j WHERE j.plan_id=p.id
            AND j.state IN ('intent','restoring'))) LIMIT 1""", (album,)))

    def journal_source_asset(self, journal_id):
        record = self.one('SELECT * FROM journal WHERE id=?', (journal_id,))
        return self.one('SELECT id FROM assets WHERE path=?', (record['src'],)) if record else None

    ASSET_QUERY = '''SELECT a.*,d.sha256 AS _sha256 FROM assets a LEFT JOIN digests d
                     ON d.path=a.path AND d.size=a.size AND d.mtime_ns=a.mtime_ns'''

    def assets(self, album):
        return self.rows(self.ASSET_QUERY+" WHERE a.album=? AND a.present=1 ORDER BY a.path", (album,))

    def asset(self, asset_id):
        return self.one(self.ASSET_QUERY+" WHERE a.id=?", (asset_id,))

    def decide(self, ids, decision, context, source="manual", *, expected=None,content=None):
        return self.decide_many({asset_id: decision for asset_id in ids}, context, source=source,expected=expected,content=content)

    @staticmethod
    def invalidate_replaced_content(db,album,paths):
        changed=[(path,) for path in paths]
        db.executemany('DELETE FROM features WHERE path=?',changed)
        db.executemany('DELETE FROM quality_cache WHERE path=?',changed)
        db.executemany("UPDATE assets SET decision='pending' WHERE path=? AND protected=0",changed)
        for table in ('reviews','decision_digests','feedback'):
            db.executemany(f'DELETE FROM {table} WHERE asset_id IN (SELECT id FROM assets WHERE path=?)',changed)
        for table in ('groups','analysis_runs','quality_runs'):
            db.execute(f'DELETE FROM {table} WHERE album=?',(album,))

    def record_content_replacement(self,aid,version,digest,path):
        from .scanner import metadata
        info=metadata(path);info['content_revision']=digest
        stat=path.stat()
        if (stat.st_size,stat.st_mtime_ns)!=tuple(version[2:4]):return
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute(self.ASSET_QUERY+' WHERE a.id=?',(aid,)).fetchone()
            # Do not invalidate a newer snapshot already recorded by another
            # task after this stale view was created.
            if not row or decision_identity(row)!=tuple(version[:4]) or row['_sha256']!=version[4]:return
            db.execute('UPDATE assets SET metadata=? WHERE id=?',(json.dumps(info,ensure_ascii=False),aid))
            db.execute('INSERT OR REPLACE INTO digests VALUES (?,?,?,?)',(row['path'],row['size'],row['mtime_ns'],digest))
            self.invalidate_replaced_content(db,row['album'],[row['path']])
            self.sync_set_hashes(db)

    def review_stamps(self, album):
        rows = self.rows('''SELECT a.id,a.size,a.mtime_ns,a.decision,r.updated
            FROM assets a LEFT JOIN reviews r ON r.asset_id=a.id
            WHERE a.album=? AND a.present=1''', (album,))
        return {str(a['id']): [a['size'],a['mtime_ns'],a['decision'],a['updated']] for a in rows}

    def reset_review_marks(self, album):
        scope = "album=? AND present=1 AND role='ordinary_jpeg' AND protected=0"
        with self.connect() as db:
            db.execute(f'DELETE FROM reviews WHERE asset_id IN (SELECT id FROM assets WHERE {scope})', (album,))
            db.execute(f'DELETE FROM decision_digests WHERE asset_id IN (SELECT id FROM assets WHERE {scope})',(album,))
            return db.execute(f"UPDATE assets SET decision='pending' WHERE {scope} AND decision IN ('keep','delete')", (album,)).rowcount

    def clear_marks(self, album):
        with self.connect() as db:
            decisions = {row['id']: 'pending' for row in db.execute("""UPDATE assets SET decision='pending'
                WHERE album=? AND present=1 AND decision IN ('keep','delete')
                AND role IN ('ordinary_jpeg','selected_jpeg','finished','extra_image') RETURNING id""", (album,))}
            db.executemany('DELETE FROM reviews WHERE asset_id=?', [(aid,) for aid in decisions])
            db.executemany('DELETE FROM decision_digests WHERE asset_id=?',[(aid,) for aid in decisions])
            return decisions

    def decide_many(self, decisions, context, source="manual", *, expected=None,content=None):
        if source not in {"manual", "adopt"}: raise ValueError("无效操作来源")
        with self.connect() as db:
            # The check and update must use the same write transaction, not a
            # newer version of the file fetched after the user clicked.
            db.execute("BEGIN IMMEDIATE")
            for asset_id, decision in decisions.items():
                if decision not in {"pending", "keep", "delete"}:
                    raise ValueError("无效状态")
                a = db.execute("SELECT * FROM assets WHERE id=? AND present=1", (asset_id,)).fetchone()
                if expected is not None and (a is None or tuple(expected.get(asset_id,())[:4])!=decision_identity(a)):
                    raise ValueError(STALE_DECISION)
                if a is None:
                    raise ValueError("照片已不在当前目录")
                if decision == "delete" and (a["protected"] or a["role"] != "ordinary_jpeg"):
                    raise ValueError("受保护或非普通 JPG，不能加入待删")
                review_context=context.get(asset_id,'manual') if isinstance(context,dict) else context
                if not isinstance(review_context,str): raise ValueError('无效复核上下文')
                if decision!='delete':
                    db.execute('DELETE FROM decision_digests WHERE asset_id=?',(asset_id,))
                elif content and asset_id in content:
                    db.execute('INSERT OR REPLACE INTO decision_digests VALUES (?,?,?,?)',
                               (asset_id,a['size'],a['mtime_ns'],content[asset_id]))
                prior=db.execute('SELECT * FROM feedback WHERE asset_id=?',(asset_id,)).fetchone()
                # A repeated adoption cannot turn an explicit choice into an AI label.
                if a['decision']==decision and prior and (prior['source']=='manual' or source=='adopt'):
                    if source == 'manual':
                        # Reaffirming a keep invalidates older secondary suggestions,
                        # without creating duplicate learning samples or training events.
                        db.execute('UPDATE reviews SET updated=MAX(updated+0.000001,?) WHERE asset_id=?', (time.time(),asset_id))
                    continue
                db.execute("UPDATE assets SET decision=? WHERE id=?", (decision, asset_id))
                if decision == "pending":
                    db.execute("DELETE FROM reviews WHERE asset_id=?", (asset_id,))
                else:
                    db.execute("INSERT OR REPLACE INTO reviews VALUES (?,?,?,?)", (asset_id, review_context, decision, time.time()))
                # Capture provenance and file identity in this same short transaction.
                # Folder protection alone is never a label. A deliberate manual
                # keep of its ordinary original is still an explicit preference.
                if a['role']=='ordinary_jpeg' and (not a['protected'] or (source=='manual' and decision=='keep')):
                    now=time.time()
                    db.execute('INSERT INTO feedback_events(asset_id,context,previous_decision,decision,source,size,mtime_ns,updated) VALUES (?,?,?,?,?,?,?,?)',
                               (asset_id,review_context,a['decision'],decision,source,a['size'],a['mtime_ns'],now))
                    if decision=='pending': db.execute('DELETE FROM feedback WHERE asset_id=?',(asset_id,))
                    else:
                        db.execute('INSERT OR REPLACE INTO feedback VALUES (?,?,?,?,?,?,?)',
                                   (asset_id,review_context,decision,source,a['size'],a['mtime_ns'],now))

    def feedback_revision(self):
        return self.one("SELECT COALESCE(MAX(id),0) AS revision FROM feedback_events WHERE source='manual'")['revision']

    def learning_state(self):
        row=self.one("SELECT data FROM learning_state WHERE key='automatic'")
        return json.loads(row['data']) if row else {}

    def feature(self, asset, version=None):
        row = self.one("SELECT * FROM features WHERE path=? AND size=? AND mtime_ns=?",
                       (asset["path"], asset["size"], asset["mtime_ns"]))
        if not row or (version is not None and row["version"] != version):
            return None
        return json.loads(row["data"])

    def save_feature(self, asset, version, data):
        self.execute("INSERT OR REPLACE INTO features VALUES (?,?,?,?,?)",
                     (asset["path"], asset["size"], asset["mtime_ns"], version, json.dumps(data)))

    def alias(self, asset_id, source_id):
        a, source = self.asset(asset_id), self.asset(source_id)
        if not a or not source or a["album"] != source["album"]:
            raise ValueError("只能关联同一拍摄组内的照片")
        if self.one("SELECT * FROM set_items WHERE asset_id=?", (asset_id,)):
            raise ValueError("请先从图集中移出这张图，再关联原片")
        self.execute("INSERT OR REPLACE INTO aliases VALUES (?,?)", (a["path"], source["logical_key"]))

    # Current content identity is derived from the versioned digest cache.
    # Keep the old nullable UNIQUE column synchronized for backwards-readable
    # libraries, but never use it as the authority for a present file.
    MEMBER_QUERY = """SELECT i.*,a.path,a.size,a.mtime_ns,a.present,
        CASE WHEN a.present=1 THEN d.sha256 ELSE i.content_hash END AS current_hash
        FROM set_items i JOIN assets a ON a.id=i.asset_id
        LEFT JOIN digests d ON d.path=a.path AND d.size=a.size AND d.mtime_ns=a.mtime_ns"""

    def member_rows(self, db=None):
        if db is not None:
            return [dict(row) for row in db.execute(self.MEMBER_QUERY)]
        return self.rows(self.MEMBER_QUERY)

    def sync_set_hashes(self, db):
        rows = self.member_rows(db)
        changes = [r for r in rows if r['present'] and r['current_hash'] != r['content_hash']]
        # Clear stale values first, including hash swaps. If changed members
        # now have identical content, retain both slots; current_hash exposes
        # the conflict regardless of which row owns the compatibility value.
        db.executemany('UPDATE set_items SET content_hash=NULL WHERE set_id=? AND slot=?',
                       [(r['set_id'],r['slot']) for r in changes])
        db.executemany('UPDATE OR IGNORE set_items SET content_hash=? WHERE set_id=? AND slot=?',
                       [(r['current_hash'],r['set_id'],r['slot']) for r in changes if r['current_hash']])

    def feature_snapshot(self, album, version=None, *, asset_ids=None):
        query = """SELECT f.* FROM features f JOIN assets a ON a.path=f.path
                   WHERE a.album=? AND f.size=a.size AND f.mtime_ns=a.mtime_ns"""
        if asset_ids is None:
            rows = self.rows(query, (album,))
        else:
            ids = list(asset_ids)
            rows = []
            for start in range(0,len(ids),500):
                part = ids[start:start+500]
                rows.extend(self.rows(query+' AND a.present=1 AND a.id IN ('+','.join('?' for _ in part)+')', (album,*part)))
        return {r["path"]: json.loads(r["data"]) for r in rows if version is None or r["version"] == version}

    def digest_snapshot(self, album):
        prefix = album + "/"
        return {r["path"]: r for r in self.rows("SELECT * FROM digests WHERE path>=? AND path<?", (prefix, prefix+"\U0010ffff"))}

    def save_features(self, entries, version):
        if not entries: return
        with self.connect() as db:
            db.executemany("INSERT OR REPLACE INTO features VALUES (?,?,?,?,?)", [
                (a["path"], a["size"], a["mtime_ns"], version, json.dumps(data)) for a, data in entries])
            db.executemany("INSERT OR REPLACE INTO digests VALUES (?,?,?,?)", [
                (a["path"], a["size"], a["mtime_ns"], data["sha256"]) for a, data in entries if not data.get("error")])

    def groups(self, album):
        return [json.loads(r["data"]) for r in self.rows("SELECT data FROM groups WHERE album=? ORDER BY id", (album,))]

    def set_review_parts(self, album, parent, members, parts):
        from .grouping import group_members
        with self.connect() as db:
            row = db.execute('SELECT data FROM groups WHERE album=? AND id=?', (album,parent)).fetchone()
            if not row: return False
            group = json.loads(row['data'])
            if not set(members).issubset(group_members(group)) or group.get('review_parts'): return False
            group['review_parts'] = parts
            return bool(db.execute('UPDATE groups SET data=? WHERE album=? AND id=? AND data=?',
                                   (json.dumps(group),album,parent,row['data'])).rowcount)

    def quality_report(self,album):
        row=self.one('SELECT data FROM quality_runs WHERE album=?',(album,))
        return json.loads(row['data']) if row else None

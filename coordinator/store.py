"""SQLite state machine. All external mutations go through Engine, never raw SQL."""
import contextlib
import hashlib
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path


def uid(prefix=''):
    return prefix + uuid.uuid4().hex


class GateError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise GateError(message)


class Connection(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.condition = threading.Condition()
        with self.connect() as db:
            db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS tasks(
              id TEXT PRIMARY KEY,kind TEXT NOT NULL,title TEXT NOT NULL,spec TEXT NOT NULL,
              state TEXT NOT NULL DEFAULT 'planned',version INTEGER NOT NULL DEFAULT 0,
              owner TEXT,revision TEXT,artifact TEXT,attempts INTEGER NOT NULL DEFAULT 0,
              failures INTEGER NOT NULL DEFAULT 0,worktree TEXT,branch TEXT,base TEXT,
              session TEXT,dispatch TEXT,dispatch_state TEXT);
            CREATE TABLE IF NOT EXISTS deps(task TEXT,dependency TEXT,
              PRIMARY KEY(task,dependency),FOREIGN KEY(task) REFERENCES tasks(id),
              FOREIGN KEY(dependency) REFERENCES tasks(id));
            CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY,task TEXT,version INTEGER,
              revision TEXT,author TEXT,verdict TEXT,findings TEXT,created REAL);
            CREATE TABLE IF NOT EXISTS submissions(id TEXT PRIMARY KEY,task TEXT,version INTEGER,
              revision TEXT,artifact TEXT,author TEXT,created REAL,UNIQUE(task,version));
            CREATE TABLE IF NOT EXISTS memory(id TEXT PRIMARY KEY,kind TEXT,body TEXT,
              author TEXT,task TEXT,accepted INTEGER DEFAULT 0,created REAL);
            CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY,sender TEXT,recipient TEXT,
              task TEXT,body TEXT,session TEXT,status TEXT DEFAULT 'pending',created REAL);
            CREATE TABLE IF NOT EXISTS agents(id TEXT PRIMARY KEY,role TEXT,token_hash TEXT UNIQUE,
              session TEXT,active INTEGER DEFAULT 1);
            CREATE TABLE IF NOT EXISTS executions(id TEXT PRIMARY KEY,agent TEXT,session TEXT,
              state TEXT,payload TEXT,created REAL);
            CREATE TABLE IF NOT EXISTS handoffs(
              execution TEXT PRIMARY KEY,planner TEXT,task TEXT,delivered INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS operator_notes(id TEXT PRIMARY KEY,agent TEXT,body TEXT,scope_hash TEXT,created REAL);
            CREATE TABLE IF NOT EXISTS chat_history(id TEXT PRIMARY KEY,agent TEXT,role TEXT,body TEXT,created REAL);
            CREATE TABLE IF NOT EXISTS planner_reads(agent TEXT,kind TEXT,reference TEXT,version INTEGER,cursor INTEGER,created REAL,PRIMARY KEY(agent,kind,reference,version));
            CREATE TABLE IF NOT EXISTS tool_results(id TEXT PRIMARY KEY,author TEXT,body TEXT,created REAL);
            CREATE TABLE IF NOT EXISTS operator_requests(id TEXT PRIMARY KEY,message TEXT UNIQUE,
              task TEXT,title TEXT,body TEXT,state TEXT,version INTEGER,note TEXT,author TEXT,created REAL);
            CREATE TABLE IF NOT EXISTS milestones(id TEXT PRIMARY KEY,title TEXT,state TEXT,version INTEGER,evidence TEXT,created REAL);
            CREATE TABLE IF NOT EXISTS milestone_tasks(milestone TEXT,task TEXT,PRIMARY KEY(milestone,task));
            CREATE TABLE IF NOT EXISTS task_dispositions(task TEXT PRIMARY KEY,disposition TEXT,replacement TEXT,reason TEXT,created REAL);
            CREATE TABLE IF NOT EXISTS execution_timing(execution TEXT PRIMARY KEY,admitted REAL,finished REAL,source TEXT);
            CREATE TABLE IF NOT EXISTS pause_intervals(id TEXT PRIMARY KEY,started REAL,ended REAL,mode TEXT);
            CREATE TABLE IF NOT EXISTS native_steps(session TEXT,message TEXT,execution TEXT,agent TEXT,created REAL,
              input_tokens INTEGER,output_tokens INTEGER,reasoning_tokens INTEGER,cached_tokens INTEGER,
              model_seconds REAL,tool_seconds REAL,PRIMARY KEY(session,message));
            CREATE TABLE IF NOT EXISTS planner_briefs(agent TEXT PRIMARY KEY,body TEXT,bindings TEXT,created REAL);
            CREATE TABLE IF NOT EXISTS native_templates(host TEXT,template TEXT,policy_hash TEXT,spec TEXT,heartbeat REAL,PRIMARY KEY(host,template));
            CREATE TABLE IF NOT EXISTS host_jobs(id TEXT PRIMARY KEY,request_key TEXT UNIQUE,template TEXT,host TEXT,policy_hash TEXT,
              parameters TEXT,task TEXT,state TEXT,lease TEXT,result TEXT,created REAL,updated REAL,parent TEXT);
            CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,
              kind TEXT,author TEXT,body TEXT,created REAL);
            ''')
            db.execute("""INSERT OR IGNORE INTO operator_requests
                SELECT m.id,m.id,m.task,substr(m.body,1,120),m.body,'pending',0,'',m.sender,m.created
                FROM messages m JOIN agents a ON a.id=m.recipient WHERE a.role='operator'""")
            db.execute("""INSERT OR IGNORE INTO execution_timing
                SELECT e.id,(SELECT min(created) FROM events WHERE kind='execution.sent' AND json_extract(body,'$.execution')=e.id),
                (SELECT max(created) FROM events WHERE kind IN ('execution.idle','execution.interrupted') AND json_extract(body,'$.execution')=e.id),
                'historical sent event' FROM executions e WHERE NOT EXISTS(SELECT 1 FROM execution_timing t WHERE t.execution=e.id)""")
            if not db.execute("SELECT 1 FROM meta WHERE key='timing_migrated_v1'").fetchone():
                opened=None
                for event in db.execute("SELECT seq,kind,created FROM events WHERE kind IN ('workflow.paused','workflow.draining','workflow.resumed') ORDER BY seq").fetchall():
                    if event['kind']=='workflow.resumed':
                        if opened:
                            db.execute('UPDATE pause_intervals SET ended=? WHERE id=?',(event['created'],opened));opened=None
                    elif opened is None:
                        opened='historical:'+str(event['seq'])
                        db.execute('INSERT OR IGNORE INTO pause_intervals VALUES(?,?,NULL,?)',(opened,event['created'],event['kind'].split('.')[-1]))
                db.execute("INSERT OR IGNORE INTO meta VALUES('timing_migrated_v1','true')")
        self.path.chmod(0o600)

    def archive_run(self):
        """Caller owns the runtime lock. Snapshot before clearing run-specific rows."""
        from contextlib import closing
        archives = self.path.parent / 'archives'
        archives.mkdir(exist_ok=True, mode=0o700)
        archive = archives / (uid('run-') + '.db')
        with self.tx() as db:
            require(not db.execute("SELECT 1 FROM host_jobs WHERE state IN ('claimed','running','uncertain') LIMIT 1").fetchone(), 'Reconcile native jobs before archiving this run')
            with self.connect() as source, closing(sqlite3.connect(archive)) as target:
                archive.chmod(0o600)
                source.backup(target)
                require(target.execute('PRAGMA integrity_check').fetchone()[0] == 'ok',
                        'Archive integrity check failed')
            for table in ('operator_notes','chat_history','planner_reads','tool_results','operator_requests','milestone_tasks','milestones','task_dispositions','execution_timing','pause_intervals','native_steps','planner_briefs','host_jobs','handoffs','deps', 'reviews', 'submissions', 'memory', 'messages',
                          'executions', 'events', 'tasks'):
                db.execute(f'DELETE FROM {table}')
            db.execute("DELETE FROM meta WHERE key='current_plan' OR key LIKE 'planner_scope:%'")
            db.execute('UPDATE agents SET session=NULL')
        return archive

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15, factory=Connection)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        return db

    @contextlib.contextmanager
    def tx(self):
        db = self.connect()
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
        with self.condition:
            self.condition.notify_all()

    @staticmethod
    def event(db, kind, author, **body):
        db.execute('INSERT INTO events(kind,author,body,created) VALUES(?,?,?,?)',
                   (kind, author, json.dumps(body), time.time()))

    def events(self, after=0, timeout=0):
        deadline = time.monotonic() + min(timeout, 55)
        with self.condition:
            while True:
                with self.connect() as db:
                    rows = [dict(r) for r in db.execute('SELECT * FROM events WHERE seq>? ORDER BY seq LIMIT 200', (after,))]
                if rows or time.monotonic() >= deadline:
                    return rows
                self.condition.wait(max(0, deadline - time.monotonic()))

    def issue(self, agent, role):
        import re
        require(bool(re.fullmatch(r'[A-Za-z0-9_-]{1,48}', agent)), 'Invalid agent ID')
        require(role in ('planner', 'worker', 'reviewer', 'operator', 'host'), 'Unknown role')
        token = uid() + uid()
        with self.tx() as db:
            old = db.execute('SELECT role FROM agents WHERE id=?', (agent,)).fetchone()
            require(not old or old['role'] == role, 'Agent identity cannot change role')
            db.execute('INSERT INTO agents(id,role,token_hash) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET token_hash=excluded.token_hash,active=1',
                       (agent, role, hashlib.sha256(token.encode()).hexdigest()))
        return token

    def auth(self, token):
        with self.connect() as db:
            row = db.execute('SELECT id,role FROM agents WHERE token_hash=? AND active=1',
                             (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        require(row is not None, 'Invalid capability')
        return dict(row)

    @staticmethod
    def task(db, task_id, version=None):
        row = db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        require(row is not None, 'Unknown task')
        if version is not None:
            require(row['version'] == version, 'Stale task version; reload task')
        return dict(row)

    @staticmethod
    def change(db, task, **values):
        values['version'] = task['version'] + 1
        fields = ','.join(f'{k}=?' for k in values)
        db.execute(f'UPDATE tasks SET {fields} WHERE id=?', (*values.values(), task['id']))

    def meta(self, key, default=None):
        with self.connect() as db:
            r = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
        return json.loads(r[0]) if r else default

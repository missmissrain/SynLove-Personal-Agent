import { mkdirSync } from 'node:fs';
import { dirname } from 'node:path';
import { randomUUID } from 'node:crypto';
import { NodeSqlDatabase } from '../../../../../../../kernel/storage/NodeSqlDatabase.mjs';
export class TaskStore {
    db;
    constructor(path){
        mkdirSync(dirname(path), {
            recursive: true
        });
        this.db = NodeSqlDatabase.open(path);
        this.db.exec(`PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;
      CREATE TABLE IF NOT EXISTS taskOrigins (id TEXT PRIMARY KEY, session TEXT NOT NULL, data TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS taskLease (id INTEGER PRIMARY KEY CHECK(id=1), owner TEXT NOT NULL, until INTEGER NOT NULL);
      CREATE TABLE IF NOT EXISTS agentTasks (
        id TEXT PRIMARY KEY, session TEXT NOT NULL, key TEXT UNIQUE NOT NULL, origin TEXT NOT NULL,
        request TEXT NOT NULL, kind TEXT NOT NULL, state TEXT NOT NULL, worker TEXT UNIQUE NOT NULL,
        timeoutMs INTEGER, result TEXT, notice TEXT, queued INTEGER NOT NULL DEFAULT 0, error TEXT,
        created INTEGER NOT NULL, updated INTEGER NOT NULL);
      CREATE INDEX IF NOT EXISTS taskPending ON agentTasks(state,queued,created);
      CREATE TABLE IF NOT EXISTS taskDeadlineNotices (
        taskId TEXT NOT NULL, deadlineAt INTEGER NOT NULL, text TEXT NOT NULL,
        queued INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(taskId,deadlineAt));
      CREATE TABLE IF NOT EXISTS taskNoticeDelivery(
        taskId TEXT PRIMARY KEY, receipt TEXT, status TEXT NOT NULL, error TEXT, updated INTEGER NOT NULL);`);
        if (!this.db.prepare('PRAGMA table_info(agentTasks)').all().some((row)=>row.name === 'timeoutMs')) this.db.exec('ALTER TABLE agentTasks ADD COLUMN timeoutMs INTEGER');
        if (!this.db.prepare('PRAGMA table_info(taskLease)').all().some((row)=>row.name === 'pid')) this.db.exec('ALTER TABLE taskLease ADD COLUMN pid INTEGER NOT NULL DEFAULT 0');
    }
    save_origin(id, session, data) {
        this.db.prepare('INSERT OR IGNORE INTO taskOrigins VALUES (?,?,?)').run(id, session, JSON.stringify(data));
    }
    get_origin(id, session) {
        const row = this.db.prepare('SELECT data FROM taskOrigins WHERE id=? AND session=?').get(id, session);
        return row ? JSON.parse(row.data) : undefined;
    }
    create_task(session, key, origin, request, kind, timeoutMs) {
        const id = randomUUID(), now = Date.now();
        this.db.prepare(`INSERT OR IGNORE INTO agentTasks
      (id,session,key,origin,request,kind,state,worker,timeoutMs,created,updated) VALUES (?,?,?,?,?,?,'queued',?,?,?,?)`).run(id, session, key, JSON.stringify(origin), request, kind, `task-${id}`, timeoutMs ?? null, now, now);
        return this.decode_row(this.db.prepare('SELECT * FROM agentTasks WHERE key=?').get(key));
    }
    get_task(id, session) {
        const row = this.db.prepare('SELECT * FROM agentTasks WHERE id=? AND session=?').get(id, session);
        if (!row) throw new Error('任务不存在或不属于当前会话');
        return this.decode_row(row);
    }
    list_tasks(session) {
        const rows = session === undefined ? this.db.prepare('SELECT * FROM agentTasks ORDER BY created').all() : this.db.prepare('SELECT * FROM agentTasks WHERE session=? ORDER BY created DESC LIMIT 20').all(session);
        return rows.map((row)=>this.decode_row(row));
    }
    pending_tasks(phase) {
        const rows = phase === 'work' ? this.db.prepare("SELECT * FROM agentTasks WHERE state='queued' ORDER BY created LIMIT 128").all() : this.db.prepare(`SELECT * FROM agentTasks WHERE queued=0
        AND state IN ('succeeded','partial','failed','cancelled','interrupted') ORDER BY created LIMIT 128`).all();
        return rows.map((row)=>this.decode_row(row));
    }
    update_task(id, patch) {
        const allow = new Set([
            'state',
            'result',
            'notice',
            'queued',
            'error',
            'timeoutMs'
        ]);
        const fields = Object.keys(patch);
        if (!fields.length || fields.some((key)=>!allow.has(key))) throw new Error('非法任务状态字段');
        this.db.prepare(`UPDATE agentTasks SET ${fields.map((key)=>`${key}=?`).join(',')},updated=? WHERE id=?`).run(...fields.map((key)=>patch[key]), Date.now(), id);
    }
    get_deadline_notice(id, deadline) {
        return this.db.prepare('SELECT * FROM taskDeadlineNotices WHERE taskId=? AND deadlineAt=?').get(id, deadline);
    }
    save_deadline_notice(id, deadline, text) {
        this.db.prepare('INSERT OR IGNORE INTO taskDeadlineNotices(taskId,deadlineAt,text) VALUES(?,?,?)').run(id, deadline, text);
    }
    queue_deadline_notice(id, deadline) {
        this.db.prepare('UPDATE taskDeadlineNotices SET queued=1 WHERE taskId=? AND deadlineAt=?').run(id, deadline);
    }
    save_notice_delivery(taskId, receipt, status, error = null) {
        this.db.prepare(`INSERT INTO taskNoticeDelivery VALUES(?,?,?,?,?)
      ON CONFLICT(taskId) DO UPDATE SET receipt=excluded.receipt,status=excluded.status,
      error=excluded.error,updated=excluded.updated`).run(taskId, receipt, status, error, Date.now());
    }
    get_notice_delivery(taskId) {
        return this.db.prepare('SELECT receipt,status,error,updated FROM taskNoticeDelivery WHERE taskId=?').get(taskId) ?? {
            status: 'not_queued'
        };
    }
    list_pending_notice_deliveries(cutoff) {
        return this.db.prepare(`SELECT t.*,d.receipt,d.status AS deliveryStatus
      FROM agentTasks t LEFT JOIN taskNoticeDelivery d ON d.taskId=t.id
      WHERE t.queued=1 AND t.notice IS NOT NULL AND
      ((d.taskId IS NULL AND t.updated>?) OR d.status NOT IN ('sent','failed_terminal','missing'))
      ORDER BY t.created LIMIT 128`).all(cutoff);
    }
    recover_tasks() {
        this.db.prepare(`UPDATE agentTasks SET state='interrupted',
      result='上次运行被中断，尚未重新执行；已有操作可能已经生效，需要核对后再继续。',
      updated=? WHERE state IN ('running','cancelling')`).run(Date.now());
    }
    claim_lease(owner) {
        const now = Date.now();
        const prior = this.db.prepare('SELECT * FROM taskLease WHERE id=1').get();
        if (prior && prior.owner !== owner && prior.pid > 0) {
            try {
                process.kill(prior.pid, 0);
            } catch (error) {
                if (error.code === 'ESRCH') this.db.prepare('DELETE FROM taskLease WHERE owner=? AND until=? AND pid=?').run(prior.owner, prior.until, prior.pid);
            }
        }
        return this.db.prepare(`INSERT INTO taskLease(id,owner,until,pid) VALUES(1,?,?,?)
      ON CONFLICT(id) DO UPDATE SET owner=excluded.owner,until=excluded.until,pid=excluded.pid
      WHERE taskLease.owner=excluded.owner OR taskLease.until<?`).run(owner, now + 30000, process.pid, now).changes === 1;
    }
    has_lease(owner) {
        return !!this.db.prepare('SELECT 1 FROM taskLease WHERE id=1 AND owner=? AND until>?').get(owner, Date.now());
    }
    release_lease(owner) {
        this.db.prepare('DELETE FROM taskLease WHERE owner=?').run(owner);
    }
    decode_row(row) {
        return {
            ...row,
            origin: JSON.parse(row.origin)
        };
    }
    close_store() {
        this.db.close();
    }
}

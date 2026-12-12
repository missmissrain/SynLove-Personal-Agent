/** 功能：中继任务持久队列。实现：仅供 TerminalRelay Hub 内部调用；注册参数沿用本模块配置，缺省值由 Hub 配置统一提供。 */
"use strict";
/**
 * 任务存储：任务的生命周期与状态机（内存版）。
 *
 * 负责的功能：
 * - `create`：按请求建任务（含截止时间、上行附件声明、初始状态 queued）；
 * - `assign` / `mark_running` / `set_progress`：派单、开跑、进度；
 * - `finish` / `fail` / `cancel`：三种终态（成功、失败、取消）；
 * - `requeue`：节点掉线或 ack 超时后把任务退回队列，次数超限就判失败；
 * - `sweep`：清理过期终态任务与超时未完成的任务（返回被清理的 id 供上层释放缓冲）；
 * - `view`：把内部结构转成 HTTP 输出的只读视图（不泄漏 ws 句柄等内部字段）；
 * - `stats`：按状态计数，给 /health 用。
 *
 * 硬约束：任务只在内存里。Hub 重启 = 未完成任务全部消失（要持久化得另加 journal，
 * 见 docs 的「已知限制」）。这样做的理由是中转层只负责「尽快把活送给节点」，
 * 不承担消息持久化的职责；需要可靠投递的调用方自己带重试。
 *
 * 注册参数（构造）：
 *   opts.max_attempts  同一任务最多派几次，默认 2
 *   opts.ttl_seconds   终态任务保留多久，默认 900
 *   opts.task_timeout_seconds 单任务总时限，默认 600
 *   opts.buffer        结果缓冲实例（用于释放附件内存）
 */
Object.defineProperty(exports, "__esModule", { value: true });
exports.taskStore = void 0;
const frames_1 = require("../protocol/frames");
class taskStore {
    map = new Map();
    opts;
    constructor(options) {
        this.opts = {
            max_attempts: options.max_attempts ?? 2,
            ttl_seconds: options.ttl_seconds ?? 900,
            task_timeout_seconds: options.task_timeout_seconds ?? 600,
            buffer: options.buffer,
        };
    }
    /**
     * 建任务。
     * 参数 req：HTTP 入参；uploads：上行附件（ASR 音频），没有就传空数组；
     * timeoutMs：覆盖默认时限（毫秒）。
     */
    create(req, uploads = [], timeoutMs) {
        const now = Date.now();
        const limit = Math.max(1000, timeoutMs ?? this.opts.task_timeout_seconds * 1000);
        const task = {
            id: (0, frames_1.new_task_id)(),
            capability: String(req.capability || '').trim(),
            status: 'queued',
            input: req.input && typeof req.input === 'object' ? req.input : {},
            meta: req.meta,
            attempts: 0,
            generation: 0,
            nodeId: null,
            createdAt: now,
            updatedAt: now,
            deadlineAt: now + limit,
            progress: 0,
            uploads: uploads.map((item, index) => ({
                aidx: index,
                mimeType: item.mimeType || 'application/octet-stream',
                kind: item.kind || 'file',
                size: item.data.length,
                data: item.data,
            })),
        };
        this.map.set(task.id, task);
        return task;
    }
    /** 取任务（不存在返回 undefined）。参数 id：任务 id。 */
    get(id) {
        return this.map.get(id);
    }
    /**
     * 列出任务（按创建时间倒序）。
     * 参数 filter：可按 status / capability / nodeId 过滤；limit：最多返回多少条（默认 50）。
     */
    list(filter = {}, limit = 50) {
        const out = [];
        for (const task of this.map.values()) {
            if (filter.status && task.status !== filter.status)
                continue;
            if (filter.capability && task.capability !== filter.capability)
                continue;
            if (filter.nodeId && task.nodeId !== filter.nodeId)
                continue;
            out.push(task);
        }
        out.sort((a, b) => b.createdAt - a.createdAt);
        return out.slice(0, Math.max(1, limit)).map((task) => this.view(task));
    }
    /**
     * 派单：状态 → assigned，attempts+1，绑定节点。
     * 参数 id：任务 id；node_id：节点 id。返回更新后的任务（可能 undefined）。
     */
    assign(id, node_id) {
        const task = this.map.get(id);
        if (!task || this.is_final(task.status))
            return undefined;
        task.status = 'assigned';
        task.attempts += 1;
        task.generation += 1;
        task.nodeId = node_id;
        task.updatedAt = Date.now();
        task.progress = 0;
        task.note = undefined;
        return task;
    }
    /** 节点接单：assigned → running。参数 id：任务 id。 */
    mark_running(id) {
        const task = this.map.get(id);
        if (!task)
            return undefined;
        if (task.status !== 'assigned' && task.status !== 'running')
            return undefined;
        task.status = 'running';
        task.updatedAt = Date.now();
        return task;
    }
    /**
     * 记进度。
     * 参数 id：任务 id；percent：0-100（可空）；note：文字说明；delta：流式增量文本（chat 用）。
     */
    set_progress(id, percent, note) {
        const task = this.map.get(id);
        if (!task || this.is_final(task.status))
            return undefined;
        if (typeof percent === 'number' && Number.isFinite(percent)) {
            task.progress = Math.max(0, Math.min(100, Math.round(percent)));
        }
        if (note)
            task.note = String(note).slice(0, 500);
        task.updatedAt = Date.now();
        return task;
    }
    /**
     * 成功收尾。
     * 参数 id：任务 id；payload：结果数据；keep_uploads：是否保留下行附件（一般 true）。
     */
    finish(id, payload) {
        const task = this.map.get(id);
        if (!task || this.is_final(task.status))
            return undefined;
        const pending = this.opts.buffer.pending_parts(id);
        if (pending.length) {
            // 有附件没发完就说完成了：判失败，免得调用方拿到半截音频还以为是好的
            return this.fail(id, 'attachment_incomplete', `附件 ${pending.join(',')} 没有发完`);
        }
        task.status = 'done';
        task.payload = payload ?? null;
        task.progress = 100;
        task.updatedAt = Date.now();
        task.finishedAt = task.updatedAt;
        task.uploads = [];
        return task;
    }
    /**
     * 失败收尾。
     * 参数 id：任务 id；code：错误码；message：错误说明。
     */
    fail(id, code, message) {
        const task = this.map.get(id);
        if (!task)
            return undefined;
        if (this.is_final(task.status))
            return undefined;
        task.status = 'failed';
        task.error = message ? `${code}: ${message}` : code;
        task.updatedAt = Date.now();
        task.finishedAt = task.updatedAt;
        task.uploads = [];
        return task;
    }
    /**
     * 取消任务（幂等）。
     * 参数 id：任务 id；reason：取消原因。
     */
    cancel(id, reason) {
        const task = this.map.get(id);
        if (!task)
            return undefined;
        if (this.is_final(task.status))
            return task;
        task.status = 'cancelled';
        task.cancel_reason = reason || 'cancelled_by_client';
        task.updatedAt = Date.now();
        task.finishedAt = task.updatedAt;
        task.uploads = [];
        return task;
    }
    /**
     * 退回队列（节点掉线 / ack 超时 / 节点拒单）。
     * 参数 id：任务 id；reason：原因（写日志用）。
     * 返回 'queued' 表示已重排，'failed' 表示次数用尽已判失败，'ignored' 表示任务已终态。
     */
    requeue(id, reason) {
        const task = this.map.get(id);
        if (!task)
            return 'ignored';
        if (this.is_final(task.status))
            return 'ignored';
        if (task.attempts >= this.opts.max_attempts) {
            this.fail(id, 'retry_exhausted', `已尝试 ${task.attempts} 次仍失败（${reason}）`);
            return 'failed';
        }
        task.status = 'queued';
        task.nodeId = null;
        task.note = reason;
        task.updatedAt = Date.now();
        return 'queued';
    }
    /**
     * 清理：过期终态 + 超时未完成。
     * 返回需要上层处理的列表（cancel 的要给节点发取消，expired 的要释放缓冲）。
     */
    sweep(now = Date.now()) {
        const expired = [];
        const removed = [];
        const timed_out = [];
        const ttl_ms = Math.max(10, this.opts.ttl_seconds) * 1000;
        for (const task of [...this.map.values()]) {
            if (this.is_final(task.status)) {
                if (task.finishedAt && now - task.finishedAt > ttl_ms) {
                    this.opts.buffer.drop(task.id);
                    this.map.delete(task.id);
                    removed.push(task.id);
                }
                continue;
            }
            if (now > task.deadlineAt) {
                task.status = 'expired';
                task.error = 'task_timeout: 超过任务时限仍未完成';
                task.updatedAt = now;
                task.finishedAt = now;
                task.uploads = [];
                timed_out.push(task);
                expired.push(task.id);
            }
        }
        return { expired, timed_out, removed };
    }
    /** 状态计数（/health 与日志用）。 */
    stats() {
        const out = { total: 0 };
        for (const task of this.map.values()) {
            out.total += 1;
            out[task.status] = (out[task.status] || 0) + 1;
        }
        return out;
    }
    /** 取某节点当前挂着的未完成任务（节点掉线时用来重排）。 */
    active_for_node(node_id) {
        const out = [];
        for (const task of this.map.values()) {
            if (task.nodeId !== node_id)
                continue;
            if (task.status === 'assigned' || task.status === 'running')
                out.push(task);
        }
        return out;
    }
    /** 取全部排队中的任务（队列泵用），按创建时间正序（先来先派）。 */
    queued() {
        const out = [...this.map.values()].filter((task) => task.status === 'queued');
        out.sort((a, b) => a.createdAt - b.createdAt);
        return out;
    }
    /** 结果附件元信息（转给任务视图）。参数 id：任务 id。 */
    attachments_of(id) {
        return this.opts.buffer.list(id);
    }
    /** 内部任务转对外视图。参数 task：内部任务。 */
    view(task) {
        return {
            id: task.id,
            capability: task.capability,
            status: task.status,
            attempts: task.attempts,
            generation: task.generation,
            nodeId: task.nodeId,
            createdAt: task.createdAt,
            updatedAt: task.updatedAt,
            deadlineAt: task.deadlineAt,
            progress: task.progress,
            note: task.note,
            payload: task.payload,
            error: task.error,
            attachments: this.attachments_of(task.id),
            meta: task.meta,
        };
    }
    /** 是否终态。参数 status：状态。 */
    is_final(status) {
        return status === 'done' || status === 'failed' || status === 'cancelled' || status === 'expired';
    }
}
exports.taskStore = taskStore;

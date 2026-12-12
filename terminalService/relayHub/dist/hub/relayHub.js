/** 功能：中继任务和连接协调。实现：仅供 TerminalRelay Hub 内部调用；注册参数沿用本模块配置，缺省值由 Hub 配置统一提供。 */
"use strict";
/**
 * Hub 核心：连接管理 + 任务编排 + 事件广播。
 *
 * 负责的功能：
 * - `attach_node` / `attach_client`：接管两条 WS 通道（节点长连接、事件订阅）；
 * - `create_task` / `cancel_task` / `get_task`：任务入口（HTTP 层只做协议转换，业务都在这）；
 * - `handle_node_frame` / `handle_node_binary`：解析节点上报（ack/progress/result/error/stats）；
 * - `pump_uploads`：节点接单后把上行附件（ASR 音频）按 64KB 分片推给它；
 * - `publish` / `subscribe_progress`：把任务事件推给订阅者（WS）与流式等待者（SSE）；
 * - `start_timers` / `stop`：心跳巡检、超时清扫、队列泵三个定时器；
 * - `stats`：/health 用的整体水位。
 *
 * 三条硬规则（都是从"中转层必须长期稳定"推出来的）：
 * 1. 任何来自网络的输入都不许把进程打崩：坏帧、死连接、乱序分片一律记日志后忽略或判任务失败；
 * 2. 节点掉线必须把任务退回队列，而不是让调用方一直等到超时；
 * 3. 结果只在内存里存 resultTtlSeconds 秒，过期即释放（VPS 没有大磁盘）。
 *
 * 注册参数（构造）：
 *   config  hub_config（端口、超时、上限都在里面）
 *   log     logger 实例
 */
var __importDefault = (this && this.__importDefault) || function (mod) {
    return (mod && mod.__esModule) ? mod : { "default": mod };
};
Object.defineProperty(exports, "__esModule", { value: true });
exports.relayHub = void 0;
const ws_1 = __importDefault(require("ws"));
const frames_1 = require("../protocol/frames");
const nodeRegistry_1 = require("./nodeRegistry");
const resultBuffer_1 = require("./resultBuffer");
const taskStore_1 = require("./taskStore");
const taskRouter_1 = require("./taskRouter");
class relayHub {
    nodes = new nodeRegistry_1.nodeRegistry();
    buffer;
    tasks;
    router;
    log;
    config;
    clients = new Map();
    /** taskId → 进度订阅者（SSE 流式用） */
    progress_listeners = new Map();
    timers = [];
    startedAt = Date.now();
    stopped = false;
    constructor(config, log) {
        this.config = config;
        this.log = log;
        this.buffer = new resultBuffer_1.resultBuffer(config.maxResultBytes, 8, config.maxBufferedBytes);
        this.tasks = new taskStore_1.taskStore({
            max_attempts: config.maxAttempts,
            ttl_seconds: config.resultTtlSeconds,
            task_timeout_seconds: config.taskTimeoutSeconds,
            buffer: this.buffer,
        });
        this.router = new taskRouter_1.taskRouter({
            store: this.tasks,
            registry: this.nodes,
            log,
            ack_timeout_ms: config.ackTimeoutSeconds * 1000,
            send_frame: (conn, frame) => this.send_text(conn, frame),
            on_ack: (task, conn) => {
                void this.pump_uploads(task, conn);
            },
            on_event: (kind, task) => this.publish_task_event(kind, task),
        });
    }
    // ---------------------------------------------------------------- 任务入口
    /**
     * 建任务并尝试立刻派出去。
     * 参数 req：任务请求；uploads：上行附件（ASR 音频）；timeout_ms：覆盖默认时限。
     */
    create_task(req, uploads = [], timeout_ms) {
        const task = this.tasks.create(req, uploads, timeout_ms);
        this.log.info(`新任务 ${task.id}（${task.capability}${uploads.length ? `，上行 ${uploads.length} 个附件` : ''}）`);
        this.publish_task_event('task.queued', task);
        const dispatched = this.router.dispatch_one(task);
        return { task, view: this.tasks.view(task), dispatched };
    }
    /** 取任务视图。参数 id：任务 id。 */
    get_task(id) {
        const task = this.tasks.get(id);
        return task ? this.tasks.view(task) : undefined;
    }
    /** 取消任务。参数 id：任务 id；reason：原因。 */
    cancel_task(id, reason = 'cancelled_by_client') {
        const task = this.router.cancel(id, reason);
        return task ? this.tasks.view(task) : undefined;
    }
    /** 能力是否在线（同步接口用来快速失败）。参数 name：能力名。 */
    capability_online(name) {
        return this.nodes.capabilities_online().some((item) => item.name === name && item.capacity > item.load);
    }
    /**
     * 订阅某任务的进度/终态（SSE 用）。
     * 参数 task_id：任务 id；listener：回调。返回取消订阅函数。
     */
    subscribe_progress(task_id, listener) {
        let set = this.progress_listeners.get(task_id);
        if (!set) {
            set = new Set();
            this.progress_listeners.set(task_id, set);
        }
        set.add(listener);
        return () => {
            const current = this.progress_listeners.get(task_id);
            if (!current)
                return;
            current.delete(listener);
            if (!current.size)
                this.progress_listeners.delete(task_id);
        };
    }
    // ---------------------------------------------------------------- WS：节点
    /**
     * 接管一条节点连接（upgrade 已完成）。
     * 参数 ws：已建立的连接；remote：对端地址（仅记录）。
     */
    attach_node(ws, remote) {
        let conn = null;
        const hello_timer = setTimeout(() => {
            if (!conn && ws.readyState === ws_1.default.OPEN) {
                this.log.warn(`节点连接 ${remote} 在 ${this.config.nodeHelloTimeoutSeconds}s 内没有发送 hello，关闭`);
                ws.close(4400, 'hello_timeout');
            }
        }, this.config.nodeHelloTimeoutSeconds * 1000);
        if (typeof hello_timer.unref === 'function')
            hello_timer.unref();
        ws.on('message', (data, is_binary) => {
            try {
                if (is_binary) {
                    if (conn)
                        this.handle_node_binary(conn, data);
                    return;
                }
                const frame = (0, frames_1.decode_text)(data.toString());
                if (!frame) {
                    this.log.warn(`节点 ${conn ? conn.id : remote} 发来无法解析的文本帧，已忽略`);
                    return;
                }
                if (!conn) {
                    if (frame.type !== 'hello') {
                        ws.close(4400, 'expect_hello');
                        return;
                    }
                    clearTimeout(hello_timer);
                    conn = this.register_node(ws, frame, remote);
                    return;
                }
                this.handle_node_frame(conn, frame);
            }
            catch (error) {
                this.log.error(`处理节点帧时异常：${error.message}`);
            }
        });
        ws.on('close', (code) => {
            clearTimeout(hello_timer);
            if (conn)
                this.drop_node(conn, `close(${code})`);
        });
        ws.on('error', (error) => {
            this.log.warn(`节点连接异常 ${conn ? conn.id : remote}：${error.message}`);
        });
    }
    /**
     * 处理 hello：注册节点、回 hello.ok。
     * 参数 ws：连接；frame：hello 帧；remote：对端地址。
     */
    register_node(ws, frame, remote) {
        const caps = Array.isArray(frame.capabilities)
            ? frame.capabilities
                .filter((item) => item && typeof item.name === 'string' && item.name)
                .map((item) => ({
                name: String(item.name),
                priority: Number.isFinite(item.priority) ? Number(item.priority) : 0,
                concurrency: Math.max(1, Number.isFinite(item.concurrency) ? Number(item.concurrency) : 1),
                meta: item.meta && typeof item.meta === 'object' ? item.meta : undefined,
            }))
            : [];
        const id = typeof frame.nodeId === 'string' && frame.nodeId ? frame.nodeId : (0, frames_1.new_node_id)();
        const old = this.nodes.get(id);
        if (old && old.ws !== ws) {
            this.log.warn(`节点 ${id} 重复上线，关闭旧连接`);
            try {
                old.ws.close(4409, 'replaced');
            }
            catch {
                /* ignore */
            }
            this.drop_node(old, 'replaced');
        }
        const conn = {
            id,
            name: typeof frame.name === 'string' && frame.name ? frame.name : id,
            ws,
            capabilities: caps,
            load: 0,
            lastUsed: 0,
            draining: Boolean(frame.draining),
            connectedAt: Date.now(),
            lastSeen: Date.now(),
            facts: frame.facts && typeof frame.facts === 'object' ? frame.facts : {},
            remote,
        };
        this.nodes.add(conn);
        this.log.info(`节点上线 ${id}（${conn.name}）能力=${caps.map((item) => `${item.name}x${item.concurrency}`).join(',') || '无'}`);
        this.send_text(conn, {
            type: 'hello.ok',
            nodeId: id,
            heartbeatSeconds: this.config.heartbeatSeconds,
            serverTime: Date.now(),
        });
        this.publish({ type: 'node.online', nodeId: id, at: Date.now() });
        // 新节点到位，立刻看看队列里有没有活
        this.router.dispatch_queued();
        return conn;
    }
    /**
     * 节点掉线：摘除、重排任务、广播。
     * 参数 conn：节点；reason：原因。
     */
    drop_node(conn, reason) {
        const current = this.nodes.get(conn.id);
        if (!current || current.ws !== conn.ws)
            return;
        this.nodes.remove(conn.id);
        this.router.handle_node_lost(conn.id);
        // 清掉可能残留的进度订阅（任务已经重排了，旧订阅者会拿到新节点的进度）
        this.log.warn(`节点下线 ${conn.id}（${reason}）`);
        this.publish({ type: 'node.offline', nodeId: conn.id, at: Date.now() });
    }
    /**
     * 处理节点上报的控制帧。
     * 参数 conn：节点；frame：帧。
     */
    handle_node_frame(conn, frame) {
        this.nodes.touch(conn.id);
        switch (frame.type) {
            case 'ping':
                this.send_text(conn, { type: 'pong', ts: frame.ts ?? Date.now() });
                return;
            case 'pong':
                return;
            case 'ack':
                this.router.handle_ack(conn, frame);
                return;
            case 'progress':
                this.handle_progress(conn, frame);
                return;
            case 'result':
                this.handle_result(conn, frame);
                return;
            case 'error': {
                const task_id = String(frame.taskId || '');
                this.log.error(`节点 ${conn.id} 报错${task_id ? `（任务 ${task_id}）` : ''}：${frame.code || ''} ${frame.message || ''}`);
                if (task_id)
                    this.fail_task(conn, task_id, String(frame.code || 'node_error'), String(frame.message || '节点报错'));
                return;
            }
            case 'node.stats':
                conn.facts.stats = { running: frame.running, queued: frame.queued, at: Date.now() };
                return;
            case 'hello':
                // 重复 hello：按最新能力刷新（节点热重载能力清单）
                conn.capabilities = Array.isArray(frame.capabilities)
                    ? frame.capabilities.map((item) => ({
                        name: String(item.name),
                        priority: Number.isFinite(item.priority) ? Number(item.priority) : 0,
                        concurrency: Math.max(1, Number.isFinite(item.concurrency) ? Number(item.concurrency) : 1),
                        meta: item.meta,
                    }))
                    : conn.capabilities;
                return;
            default:
                this.log.debug(`节点 ${conn.id} 发来未知帧类型 ${frame.type}`);
        }
    }
    /**
     * 进度帧：更新任务并广播（带 delta 的会推给 SSE 等待者）。
     * 参数 conn：节点；frame：progress 帧。
     */
    handle_progress(conn, frame) {
        const task_id = String(frame.taskId || '');
        const task = this.tasks.get(task_id);
        if (!task || task.nodeId !== conn.id)
            return;
        if (Number.isFinite(frame.generation) && Number(frame.generation) !== task.generation)
            return;
        this.tasks.set_progress(task_id, Number(frame.percent), frame.note ? String(frame.note) : undefined);
        const event = {
            type: 'task.progress',
            taskId: task_id,
            capability: task.capability,
            status: task.status,
            progress: task.progress,
            note: task.note,
            delta: typeof frame.delta === 'string' ? frame.delta : undefined,
            at: Date.now(),
        };
        this.publish(event);
    }
    /**
     * 结果帧：收尾任务（成功或失败），广播，唤醒等待者。
     * 参数 conn：节点；frame：result 帧。
     */
    handle_result(conn, frame) {
        const task_id = String(frame.taskId || '');
        const task = this.tasks.get(task_id);
        if (!task) {
            this.log.warn(`节点 ${conn.id} 上报了未知任务 ${task_id} 的结果，忽略`);
            return;
        }
        if (task.nodeId !== conn.id) {
            this.log.warn(`任务 ${task_id} 已重派给别的节点，忽略 ${conn.id} 迟到的结果`);
            this.buffer.drop(task_id);
            return;
        }
        if (Number.isFinite(frame.generation) && Number(frame.generation) !== task.generation) {
            this.log.warn(`任务 ${task_id} 收到上一轮的迟到结果（代数不符），忽略`);
            return;
        }
        this.router.settle(task_id, conn.id);
        if (frame.ok === false) {
            this.fail_task(conn, task_id, String(frame.code || 'node_error'), String(frame.error || '节点返回失败'));
            return;
        }
        const done = this.tasks.finish(task_id, frame.payload ?? null);
        if (!done) {
            const failed = this.tasks.get(task_id);
            this.log.error(`任务 ${task_id} 收尾失败：${failed?.error || '未知原因'}`);
            this.publish_task_event('task.failed', failed);
            return;
        }
        const ms = done.updatedAt - done.createdAt;
        this.log.info(`任务完成 ${task_id}（${done.capability}，${ms}ms，附件 ${this.tasks.attachments_of(task_id).length} 个）`);
        this.publish_task_event('task.done', done);
        this.router.dispatch_queued();
    }
    /**
     * 判任务失败（节点报错 / 分片错误 / 超时统一走这里）。
     * 参数 conn：节点；task_id：任务；code/message：错误。
     */
    fail_task(conn, task_id, code, message) {
        const task = this.tasks.get(task_id);
        if (!task)
            return;
        if (conn && task.nodeId === conn.id)
            this.router.settle(task_id, conn.id);
        const failed = this.tasks.fail(task_id, code, message);
        if (!failed)
            return;
        this.log.error(`任务失败 ${task_id}：${failed.error}`);
        this.publish_task_event('task.failed', failed);
        this.router.dispatch_queued();
    }
    /**
     * 节点回传的二进制分片。
     * 参数 conn：节点；payload：原始二进制。
     */
    handle_node_binary(conn, payload) {
        const decoded = (0, frames_1.decode_binary)(payload);
        if (!decoded) {
            this.log.warn(`节点 ${conn.id} 发来无法解析的二进制帧，已忽略`);
            return;
        }
        const { header, body } = decoded;
        if (header.dir !== 'down') {
            this.log.warn(`节点 ${conn.id} 发来 dir=${header.dir} 的二进制帧，忽略`);
            return;
        }
        const task = this.tasks.get(header.taskId);
        if (!task)
            return;
        if (task.nodeId !== conn.id)
            return;
        const result = this.buffer.append(header, body);
        if (!result.ok) {
            this.log.error(`任务 ${header.taskId} 附件 ${header.aidx} 分片出错：${result.message}`);
            this.fail_task(conn, header.taskId, result.code || 'bad_chunk', result.message || '分片错误');
            return;
        }
        if (header.last) {
            this.log.debug(`任务 ${header.taskId} 附件 ${header.aidx} 收齐（${body.length} 字节一片收尾）`);
        }
    }
    /**
     * 把任务的上行附件推给节点（分片，带背压保护）。
     * 参数 task：任务；conn：节点。
     */
    async pump_uploads(task, conn) {
        if (!task.uploads.length)
            return;
        const uploads = task.uploads.slice();
        for (const item of uploads) {
            const chunks = (0, frames_1.slice_chunks)(item.data, 64 * 1024);
            for (let seq = 0; seq < chunks.length; seq += 1) {
                const header = {
                    taskId: task.id,
                    dir: 'up',
                    aidx: item.aidx,
                    seq,
                    last: seq === chunks.length - 1,
                    mimeType: item.mimeType,
                    kind: item.kind,
                    size: item.size,
                };
                const ok = await this.send_binary(conn, header, chunks[seq]);
                if (!ok) {
                    this.log.warn(`向 ${conn.id} 推送任务 ${task.id} 的上行附件失败，任务将等待超时`);
                    return;
                }
            }
        }
        this.log.debug(`任务 ${task.id} 上行附件已全部推送（${uploads.map((item) => item.size).join(',')} 字节）`);
    }
    // ---------------------------------------------------------------- WS：客户端
    /**
     * 接管一条事件订阅连接。
     * 参数 ws：连接；remote：对端地址。
     * 协议：连上后客户端可发 {type:'subscribe', taskId?} 只看某任务，或 {type:'ping'}。
     */
    attach_client(ws, remote) {
        const id = (0, frames_1.new_client_id)();
        const client = { id, ws, remote, tasks: new Set() };
        this.clients.set(id, client);
        this.log.info(`订阅者接入 ${id}（${remote}）`);
        ws.on('message', (data, is_binary) => {
            if (is_binary)
                return;
            const frame = (0, frames_1.decode_text)(data.toString());
            if (!frame)
                return;
            if (frame.type === 'ping') {
                this.send_raw(ws, { type: 'pong', ts: frame.ts ?? Date.now() });
                return;
            }
            if (frame.type === 'subscribe' && typeof frame.taskId === 'string') {
                client.tasks.add(frame.taskId);
                return;
            }
            if (frame.type === 'unsubscribe' && typeof frame.taskId === 'string') {
                client.tasks.delete(frame.taskId);
            }
        });
        ws.on('close', () => {
            this.clients.delete(id);
            this.log.info(`订阅者离开 ${id}`);
        });
        ws.on('error', () => {
            this.clients.delete(id);
        });
        this.send_raw(ws, { type: 'hello.ok', clientId: id, heartbeatSeconds: this.config.heartbeatSeconds, serverTime: Date.now() });
    }
    // ---------------------------------------------------------------- 广播
    /**
     * 广播一个事件给所有订阅者。
     * 参数 event：事件。
     */
    publish(event) {
        const payload = JSON.stringify({ type: 'event', event });
        for (const client of this.clients.values()) {
            if (client.ws.readyState !== ws_1.default.OPEN)
                continue;
            if (client.tasks.size && event.taskId && !client.tasks.has(event.taskId))
                continue;
            try {
                client.ws.send(payload);
            }
            catch {
                /* 单个订阅者写失败不影响别人 */
            }
        }
        if (event.taskId) {
            const listeners = this.progress_listeners.get(event.taskId);
            if (listeners) {
                for (const listener of [...listeners]) {
                    try {
                        listener(event);
                    }
                    catch (error) {
                        this.log.warn(`进度订阅回调异常：${error.message}`);
                    }
                }
                if (event.type === 'task.done' || event.type === 'task.failed' ||
                    event.type === 'task.cancelled' || event.type === 'task.expired') {
                    this.progress_listeners.delete(event.taskId);
                }
            }
        }
    }
    /**
     * 把内部任务转成事件并广播。
     * 参数 kind：事件类型；task：任务。
     */
    publish_task_event(kind, task) {
        this.publish({
            type: kind,
            taskId: task.id,
            capability: task.capability,
            status: task.status,
            progress: task.progress,
            note: task.note,
            error: task.error,
            nodeId: task.nodeId || undefined,
            at: Date.now(),
        });
    }
    // ---------------------------------------------------------------- 定时器
    /** 启动心跳、清扫、队列泵三个定时器（重复调用无副作用）。 */
    start_timers() {
        this.stop_timers();
        // 1) 心跳：给所有节点与订阅者发 ping；超时未响应的节点直接摘掉
        const beat = setInterval(() => {
            const now = Date.now();
            for (const conn of this.nodes.all()) {
                if (now - conn.lastSeen > this.config.heartbeatTimeoutSeconds * 1000) {
                    this.log.warn(`节点 ${conn.id} 心跳超时（${now - conn.lastSeen}ms 无帧），断开`);
                    try {
                        conn.ws.terminate();
                    }
                    catch {
                        /* ignore */
                    }
                    this.drop_node(conn, 'heartbeat_timeout');
                    continue;
                }
                this.send_text(conn, { type: 'ping', ts: now });
            }
            for (const client of this.clients.values()) {
                if (client.ws.readyState === ws_1.default.OPEN)
                    this.send_raw(client.ws, { type: 'ping', ts: now });
            }
        }, Math.max(1000, this.config.heartbeatSeconds * 1000));
        // 2) 清扫：超时任务判失败、终态结果过期释放
        const sweep = setInterval(() => {
            const result = this.tasks.sweep();
            for (const task of result.timed_out) {
                this.log.error(`任务超时 ${task.id}（${task.capability}），判失败并通知节点`);
                this.router.settle(task.id, task.nodeId);
                const conn = task.nodeId ? this.nodes.get(task.nodeId) : undefined;
                if (conn)
                    this.send_text(conn, { type: 'cancel', taskId: task.id, reason: 'timeout' });
                this.publish_task_event('task.failed', task);
            }
            if (result.removed.length) {
                this.log.debug(`清理过期结果 ${result.removed.length} 个`);
            }
        }, Math.max(5, this.config.sweepSeconds) * 1000);
        // 3) 队列泵：节点一空出来就派活
        const pump = setInterval(() => {
            try {
                this.router.dispatch_queued();
            }
            catch (error) {
                this.log.error(`队列泵异常：${error.message}`);
            }
        }, Math.max(50, this.config.queuePumpMs));
        for (const timer of [beat, sweep, pump]) {
            if (typeof timer.unref === 'function')
                timer.unref();
            this.timers.push(timer);
        }
    }
    /** 停掉所有定时器。 */
    stop_timers() {
        for (const timer of this.timers)
            clearInterval(timer);
        this.timers = [];
    }
    /** 停服务：关定时器、关所有连接。 */
    stop() {
        this.stopped = true;
        this.stop_timers();
        for (const conn of this.nodes.all()) {
            try {
                conn.ws.close(1001, 'hub_shutdown');
            }
            catch {
                /* ignore */
            }
        }
        for (const client of this.clients.values()) {
            try {
                client.ws.close(1001, 'hub_shutdown');
            }
            catch {
                /* ignore */
            }
        }
        this.nodes.all().forEach((conn) => this.nodes.remove(conn.id));
        this.clients.clear();
    }
    /** 服务是否已停。 */
    is_stopped() {
        return this.stopped;
    }
    /** 整体水位（/health 用）。 */
    stats() {
        return {
            uptimeSeconds: Math.round((Date.now() - this.startedAt) / 1000),
            nodes: this.nodes.size(),
            capabilities: this.nodes.capabilities_online(),
            tasks: this.tasks.stats(),
            bufferedResults: this.buffer.task_count(),
            bufferedBytes: this.buffer.total_bytes(),
            bufferedLimit: this.config.maxBufferedBytes,
            subscribers: this.clients.size,
        };
    }
    // ---------------------------------------------------------------- 发送小工具
    /**
     * 发文本帧。
     * 参数 conn：节点；frame：帧。返回是否发出。
     */
    send_text(conn, frame) {
        return this.send_raw(conn.ws, frame);
    }
    /**
     * 往任意连接发文本帧（失败只返回 false，不抛）。
     * 参数 ws：连接；frame：帧。
     */
    send_raw(ws, frame) {
        if (!ws || ws.readyState !== ws_1.default.OPEN)
            return false;
        try {
            ws.send(JSON.stringify(frame));
            return true;
        }
        catch (error) {
            this.log.debug(`发送帧失败：${error.message}`);
            return false;
        }
    }
    /**
     * 发二进制帧（带背压保护：缓冲超过 4MB 就先等一拍）。
     * 参数 conn：节点；header：帧头；body：字节。
     */
    async send_binary(conn, header, body) {
        const ws = conn.ws;
        if (ws.readyState !== ws_1.default.OPEN)
            return false;
        let guard = 0;
        while (ws.bufferedAmount > 4 * 1024 * 1024 && guard < 100) {
            await new Promise((resolve) => setTimeout(resolve, 20));
            guard += 1;
            if (ws.readyState !== ws_1.default.OPEN)
                return false;
        }
        return new Promise((resolve) => {
            try {
                ws.send((0, frames_1.encode_binary)(header, body), { binary: true }, (error) => resolve(!error));
            }
            catch {
                resolve(false);
            }
        });
    }
}
exports.relayHub = relayHub;

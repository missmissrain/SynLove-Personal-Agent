/** 功能：能力路由与任务分派。实现：仅供 TerminalRelay Hub 内部调用；注册参数沿用本模块配置，缺省值由 Hub 配置统一提供。 */
"use strict";
/**
 * 任务路由：把排队任务派给最合适的节点，并处理接单确认、超时与掉线重派。
 *
 * 负责的功能：
 * - `dispatch_queued`：队列泵，把能派的任务都派出去（没空闲节点就留着）；
 * - `dispatch_one`：给单个任务挑节点、发 task 帧、起 ack 超时定时器；
 * - `handle_ack`：节点接单/拒单；拒单立刻重排（机会用尽则判失败）；
 * - `settle`：任务收尾时清定时器、减负载（成功/失败/取消都要调，防止负载泄漏）；
 * - `handle_node_lost`：节点掉线时把它身上的任务全部退回队列；
 * - `cancel`：给正在跑该任务的节点发 cancel（任务已终态就什么都不做）。
 *
 * 为什么把「上报结果」留给 Hub：结果要写进内存缓冲、要广播事件、要拼 OpenAI 响应，
 * 这些都不属于「路由」的职责；路由只管「这件活应该由谁干、干不成怎么再找人」。
 *
 * 注册参数（构造）：
 *   store          任务存储
 *   registry       节点注册表
 *   logger         日志器
 *   ack_timeout_ms 派单后等 ack 的毫秒数，默认 15000
 *   send_frame     发文本帧到节点的函数（Hub 提供，返回是否发出）
 *   on_ack         节点接单后的回调（Hub 用它开始推上行分片）
 *   on_event       任务状态变化回调（Hub 用它广播事件、写日志）
 */
Object.defineProperty(exports, "__esModule", { value: true });
exports.taskRouter = void 0;
class taskRouter {
    store;
    registry;
    log;
    ack_timeout_ms;
    send_frame;
    on_ack;
    on_event;
    /** 任务 id → ack 超时定时器 */
    ack_timers = new Map();
    constructor(options) {
        this.store = options.store;
        this.registry = options.registry;
        this.log = options.log;
        this.ack_timeout_ms = Math.max(1000, options.ack_timeout_ms ?? 15000);
        this.send_frame = options.send_frame;
        this.on_ack = options.on_ack;
        this.on_event = options.on_event;
    }
    /**
     * 队列泵：把排队中的任务尽量派出去。
     * 参数 max：一次最多派多少个（默认 100，防止一次循环太久）。
     * 返回实际派出去的数量。
     */
    dispatch_queued(max = 100) {
        let count = 0;
        for (const task of this.store.queued()) {
            if (count >= max)
                break;
            if (this.dispatch_one(task))
                count += 1;
        }
        return count;
    }
    /**
     * 派单个任务。
     * 参数 task：排队任务。返回 true 表示已派出。
     */
    dispatch_one(task) {
        if (task.status !== 'queued')
            return false;
        const conn = this.registry.pick(task.capability);
        if (!conn)
            return false;
        const assigned = this.store.assign(task.id, conn.id);
        if (!assigned)
            return false;
        this.registry.increase_load(conn.id);
        const frame = {
            type: 'task',
            taskId: assigned.id,
            capability: assigned.capability,
            input: assigned.input,
            meta: assigned.meta,
            generation: assigned.generation,
            attempt: assigned.attempts,
            timeoutMs: Math.max(1000, assigned.deadlineAt - Date.now()),
            // 上行附件清单（不含数据本身，数据走二进制帧）
            uploads: assigned.uploads.map((item) => ({
                aidx: item.aidx,
                mimeType: item.mimeType,
                kind: item.kind,
                size: item.size,
            })),
        };
        const sent = this.send_frame(conn, frame);
        if (!sent) {
            // 帧没发出去（连接刚好断了）：把负载还回去，任务保持排队
            this.registry.decrease_load(conn.id);
            assigned.status = 'queued';
            assigned.nodeId = null;
            assigned.attempts = Math.max(0, assigned.attempts - 1);
            return false;
        }
        this.log.info(`派单 ${assigned.id} → ${conn.id}（${assigned.capability}，第 ${assigned.attempts} 次）`);
        // ack 超时：节点可能卡死或网络断了，重新找人
        const timer = setTimeout(() => {
            this.ack_timers.delete(task.id);
            const current = this.store.get(task.id);
            if (!current || current.nodeId !== conn.id || current.status !== 'assigned')
                return;
            this.log.warn(`派单 ${task.id} 到 ${conn.id} 后 ${this.ack_timeout_ms}ms 没有 ack，重新排队`);
            this.settle(task.id, conn.id);
            this.requeue(task.id, 'ack_timeout');
        }, this.ack_timeout_ms);
        if (typeof timer.unref === 'function')
            timer.unref();
        this.ack_timers.set(task.id, timer);
        return true;
    }
    /**
     * 处理节点接单确认。
     * 参数 conn：节点；frame：ack 帧（{taskId, accepted, reason?}）。
     */
    handle_ack(conn, frame) {
        const task_id = String(frame.taskId || '');
        const task = this.store.get(task_id);
        if (!task)
            return;
        if (task.nodeId !== conn.id)
            return;
        // 代数对不上 = 这是上一轮派单的迟到 ack，忽略
        if (Number.isFinite(frame.generation) && Number(frame.generation) !== task.generation)
            return;
        this.clear_ack(task_id);
        if (frame.accepted === false) {
            const reason = String(frame.reason || 'rejected');
            this.log.warn(`节点 ${conn.id} 拒绝任务 ${task_id}：${reason}`);
            this.settle(task_id, conn.id);
            this.requeue(task_id, `rejected:${reason}`);
            return;
        }
        this.store.mark_running(task_id);
        this.on_event?.('task.started', task);
        if (this.on_ack)
            this.on_ack(task, conn);
    }
    /**
     * 任务收尾时调用：清 ack 定时器、把负载还给节点。
     * 参数 task_id：任务 id；node_id：当时执行它的节点（可为 null）。
     */
    settle(task_id, node_id) {
        this.clear_ack(task_id);
        if (node_id)
            this.registry.decrease_load(node_id);
    }
    /**
     * 任务退回队列（内部统一入口，带日志与事件）。
     * 参数 task_id：任务 id；reason：原因。
     */
    requeue(task_id, reason) {
        const outcome = this.store.requeue(task_id, reason);
        const task = this.store.get(task_id);
        if (task) {
            if (outcome === 'failed') {
                this.log.error(`任务 ${task_id} 重试耗尽，判失败：${reason}`);
                this.on_event?.('task.failed', task);
            }
            else if (outcome === 'queued') {
                this.log.info(`任务 ${task_id} 重新排队：${reason}`);
                this.on_event?.('task.queued', task);
            }
        }
        return outcome;
    }
    /**
     * 节点掉线：把它身上的任务全部退回队列。
     * 参数 node_id：节点 id。返回受影响的任务数。
     */
    handle_node_lost(node_id) {
        const active = this.store.active_for_node(node_id);
        for (const task of active) {
            this.settle(task.id, node_id);
            this.requeue(task.id, 'node_lost');
        }
        if (active.length)
            this.log.warn(`节点 ${node_id} 掉线，${active.length} 个任务已重排`);
        return active.length;
    }
    /**
     * 取消任务：任务终态 + 通知正在跑的节点。
     * 参数 task_id：任务 id；reason：原因。
     */
    cancel(task_id, reason) {
        const task = this.store.get(task_id);
        if (!task)
            return undefined;
        const node_id = task.nodeId;
        const already_final = this.store.is_final(task.status);
        const cancelled = this.store.cancel(task_id, reason);
        if (!already_final) {
            this.settle(task_id, node_id);
            const conn = node_id ? this.registry.get(node_id) : undefined;
            if (conn)
                this.send_frame(conn, { type: 'cancel', taskId: task_id, reason });
            this.on_event?.('task.cancelled', cancelled || task);
        }
        return cancelled;
    }
    /** 清掉某任务的 ack 定时器。参数 task_id：任务 id。 */
    clear_ack(task_id) {
        const timer = this.ack_timers.get(task_id);
        if (timer) {
            clearTimeout(timer);
            this.ack_timers.delete(task_id);
        }
    }
}
exports.taskRouter = taskRouter;

/** 功能：节点注册与在线状态。实现：仅供 TerminalRelay Hub 内部调用；注册参数沿用本模块配置，缺省值由 Hub 配置统一提供。 */
"use strict";
/**
 * 节点注册表：记录在线工作节点、它们的能力、优先级与当前负载。
 *
 * 负责的功能：
 * - `add` / `remove` / `get` / `all`：节点连接的增删查；
 * - `touch`：收到任何帧就刷新 lastSeen（心跳判定用）；
 * - `pick`：按「能力 → 有空闲槽位 → 优先级高 → 负载比低 → 最近更久没用过」挑一个节点；
 * - `increase_load` / `decrease_load`：Hub 侧自己记的负载（派单 +1、收尾 -1），
 *   不依赖节点自报，避免节点卡死却一直说自己空闲；
 * - `mark_drain`：滚动升级时让节点停止接新任务；
 * - `snapshot`：给 GET /v1/nodes 与 /health 用的序列化视图。
 *
 * 注册参数（构造）：无。
 */
Object.defineProperty(exports, "__esModule", { value: true });
exports.nodeRegistry = void 0;
class nodeRegistry {
    map = new Map();
    /**
     * 注册（同 id 重复注册时替换旧的，旧连接由调用方负责关掉）。
     * 参数 conn：节点连接。
     */
    add(conn) {
        this.map.set(conn.id, conn);
    }
    /** 移除节点并返回它。参数 id：节点 id。 */
    remove(id) {
        const conn = this.map.get(id);
        if (conn)
            this.map.delete(id);
        return conn;
    }
    /** 取节点。参数 id：节点 id。 */
    get(id) {
        return this.map.get(id);
    }
    /** 全部节点（数组快照）。 */
    all() {
        return [...this.map.values()];
    }
    /** 刷新活跃时间。参数 id：节点 id。 */
    touch(id) {
        const conn = this.map.get(id);
        if (conn)
            conn.lastSeen = Date.now();
    }
    /** 负载 +1（派单时）。参数 id：节点 id。 */
    increase_load(id) {
        const conn = this.map.get(id);
        if (conn) {
            conn.load += 1;
            conn.lastUsed = Date.now();
        }
    }
    /** 负载 -1（收尾/重排时，不会低于 0）。参数 id：节点 id。 */
    decrease_load(id) {
        const conn = this.map.get(id);
        if (conn && conn.load > 0)
            conn.load -= 1;
    }
    /** 设置排空标记。参数 id：节点 id；on：是否排空。 */
    mark_drain(id, on) {
        const conn = this.map.get(id);
        if (conn)
            conn.draining = on;
    }
    /**
     * 挑一个最合适的节点。
     * 参数 capability：能力名。
     * 规则（依次）：有这个能力 → 不在排空 → 还有空闲槽位（load < concurrency）
     *            → priority 高的先 → 负载比低的先 → 最久没被用过的先（打散流量）。
     * 返回 null 表示当前没有可用节点（调用方保持任务排队）。
     */
    pick(capability) {
        const candidates = [];
        for (const conn of this.map.values()) {
            if (conn.draining)
                continue;
            const spec = conn.capabilities.find((item) => item.name === capability);
            if (!spec)
                continue;
            const concurrency = Math.max(1, spec.concurrency ?? 1);
            if (conn.load >= concurrency)
                continue;
            candidates.push({
                conn,
                priority: spec.priority ?? 0,
                ratio: conn.load / concurrency,
            });
        }
        if (!candidates.length)
            return null;
        candidates.sort((a, b) => {
            if (b.priority !== a.priority)
                return b.priority - a.priority;
            if (a.ratio !== b.ratio)
                return a.ratio - b.ratio;
            if (a.conn.lastUsed !== b.conn.lastUsed)
                return a.conn.lastUsed - b.conn.lastUsed;
            return a.conn.lastSeen - b.conn.lastSeen;
        });
        return candidates[0].conn;
    }
    /** 当前有哪些能力在线（去重）。 */
    capabilities_online() {
        const acc = new Map();
        for (const conn of this.map.values()) {
            for (const spec of conn.capabilities) {
                const item = acc.get(spec.name) || { name: spec.name, nodes: 0, capacity: 0, load: 0, priority: 0 };
                item.nodes += 1;
                item.capacity += Math.max(1, spec.concurrency ?? 1);
                item.load += conn.load;
                item.priority = Math.max(item.priority, spec.priority ?? 0);
                acc.set(spec.name, item);
            }
        }
        return [...acc.values()].sort((a, b) => a.name.localeCompare(b.name));
    }
    /** 序列化视图（给 HTTP 与日志）。 */
    snapshot() {
        return this.all().map((conn) => ({
            id: conn.id,
            name: conn.name,
            remote: conn.remote,
            capabilities: conn.capabilities,
            load: conn.load,
            lastUsed: conn.lastUsed,
            draining: conn.draining,
            connectedAt: conn.connectedAt,
            lastSeen: conn.lastSeen,
            facts: conn.facts,
        }));
    }
    /** 在线节点数。 */
    size() {
        return this.map.size;
    }
}
exports.nodeRegistry = nodeRegistry;

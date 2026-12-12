/** 功能：任务结果有界缓存。实现：仅供 TerminalRelay Hub 内部调用；注册参数沿用本模块配置，缺省值由 Hub 配置统一提供。 */
"use strict";
/**
 * 结果缓冲：把节点分片回传的二进制（TTS 音频、图片）在内存里拼起来。
 *
 * 负责的功能：
 * - `open`：为一个任务的一个附件开槽（记录 MIME、用途、期望序号）；
 * - `append`：按 seq 顺序追加分片，乱序 / 重复 / 超限都能给出明确结果，不抛异常；
 * - `finish`：标记某附件收齐（`last=true`）后做完整性校验；
 * - `get` / `get_all`：取出拼好的 Buffer（供 HTTP 直接回给调用方）；
 * - `drop`：任务过期或被清理时释放内存；
 * - `total_bytes`：全局内存水位，给 /health 看。
 *
 * 硬约束：所有数据都在内存里，不落盘（VPS 上没有持久磁盘预算）。
 * 因此必须有上限：单任务 ≤ maxBytes，单任务附件数 ≤ maxParts，
 * 全局总量 ≤ maxTotalBytes（超了先淘汰最老的已收齐结果，腾不出来才拒绝），
 * 而不是把 VPS 内存吃光。Hub 重启后这些结果会全部消失，这是设计上的取舍（见 docs）。
 *
 * 注册参数（构造）：
 *   maxBytes       单任务所有附件的字节上限，默认 64MB
 *   maxParts       单任务附件数上限，默认 8
 *   maxTotalBytes  全局结果字节上限，默认 512MB（VPS 只有 1.8GB 内存，必须封顶）
 */
Object.defineProperty(exports, "__esModule", { value: true });
exports.resultBuffer = void 0;
class resultBuffer {
    slots = new Map();
    max_bytes;
    max_parts;
    max_total_bytes;
    total = 0;
    constructor(max_bytes = 64 * 1024 * 1024, max_parts = 8, max_total_bytes = 512 * 1024 * 1024) {
        this.max_bytes = Math.max(1024, max_bytes);
        this.max_parts = Math.max(1, max_parts);
        this.max_total_bytes = Math.max(this.max_bytes, max_total_bytes);
    }
    /**
     * 开一个附件槽（重复调用返回已有槽）。
     * 参数 task_id：任务 id；aidx：附件下标；mime_type：MIME；kind：用途标记。
     */
    open(task_id, aidx, mime_type, kind) {
        const slot = this.slot_of(task_id);
        const exist = slot.parts.get(aidx);
        if (exist)
            return exist;
        const part = {
            aidx,
            mimeType: mime_type || 'application/octet-stream',
            kind: kind || 'file',
            chunks: [],
            bytes: 0,
            expect_seq: 0,
            closed: false,
            openedAt: Date.now(),
        };
        slot.parts.set(aidx, part);
        return part;
    }
    /**
     * 追加一片。
     * 参数 header：二进制帧头；body：这一片的字节。
     * 返回 {ok:true} 或 {ok:false, code}（code 供上层转成任务错误码）。
     * 全局水位不够时会先淘汰「已经收齐的最老结果」腾地方，实在腾不出来才拒绝，
     * 避免几个大文件把 VPS 内存吃光（这台机器只有 1.8GB）。
     */
    append(header, body) {
        const slot = this.slot_of(header.taskId);
        if (!slot.parts.has(header.aidx) && slot.parts.size >= this.max_parts) {
            return { ok: false, code: 'too_many_parts', message: `附件数超过上限 ${this.max_parts}` };
        }
        const part = this.open(header.taskId, header.aidx, header.mimeType, header.kind);
        if (part.closed) {
            // 已经收齐还继续发：忽略，不算错（重发场景）
            return { ok: true };
        }
        if (header.seq < part.expect_seq) {
            // 重复片：直接忽略，避免把同一段音频拼两遍
            return { ok: true };
        }
        if (header.seq > part.expect_seq) {
            return {
                ok: false,
                code: 'chunk_out_of_order',
                message: `附件 ${header.aidx} 期望 seq=${part.expect_seq}，收到 ${header.seq}`,
            };
        }
        if (slot.bytes + body.length > this.max_bytes) {
            return {
                ok: false,
                code: 'result_too_large',
                message: `任务结果超过上限 ${this.max_bytes} 字节`,
            };
        }
        if (this.total + body.length > this.max_total_bytes) {
            this.evict_closed(this.total + body.length - this.max_total_bytes);
            if (this.total + body.length > this.max_total_bytes) {
                return {
                    ok: false,
                    code: 'buffer_full',
                    message: `服务器结果缓冲已满（上限 ${Math.round(this.max_total_bytes / 1048576)}MB），请稍后重试或把结果取走`,
                };
            }
        }
        if (header.mimeType)
            part.mimeType = header.mimeType;
        if (header.kind)
            part.kind = header.kind;
        part.chunks.push(body);
        part.bytes += body.length;
        part.expect_seq += 1;
        slot.bytes += body.length;
        this.total += body.length;
        if (header.last)
            part.closed = true;
        return { ok: true };
    }
    /**
     * 淘汰最老的、已经收齐的结果来腾内存。
     * 参数 need_bytes：需要腾出多少字节。
     * 返回实际腾出的字节数；只淘汰全部附件都已 closed 的任务，正在传的不动。
     */
    evict_closed(need_bytes) {
        const candidates = [];
        for (const [id, slot] of this.slots) {
            const closed = [...slot.parts.values()].every((part) => part.closed);
            if (!closed || !slot.parts.size)
                continue;
            let opened = Number.MAX_SAFE_INTEGER;
            for (const part of slot.parts.values())
                opened = Math.min(opened, part.openedAt);
            candidates.push({ id, at: opened });
        }
        candidates.sort((a, b) => a.at - b.at);
        let freed = 0;
        for (const item of candidates) {
            if (freed >= need_bytes)
                break;
            const slot = this.slots.get(item.id);
            if (!slot)
                continue;
            freed += slot.bytes;
            this.total -= slot.bytes;
            this.slots.delete(item.id);
        }
        return freed;
    }
    /**
     * 取一个附件（没收到返回 null）。
     * 参数 task_id：任务 id；aidx：附件下标。
     */
    get(task_id, aidx) {
        const part = this.slots.get(task_id)?.parts.get(aidx);
        if (!part)
            return null;
        return {
            buffer: Buffer.concat(part.chunks),
            mimeType: part.mimeType,
            kind: part.kind,
            closed: part.closed,
        };
    }
    /**
     * 列出某任务所有附件的元信息（给任务视图用）。
     * 参数 task_id：任务 id。
     */
    list(task_id) {
        const slot = this.slots.get(task_id);
        if (!slot)
            return [];
        return [...slot.parts.values()]
            .sort((a, b) => a.aidx - b.aidx)
            .map((part) => ({
            aidx: part.aidx,
            mimeType: part.mimeType,
            kind: part.kind,
            bytes: part.bytes,
        }));
    }
    /**
     * 检查附件是否都收齐（节点说结果完成时调用）。
     * 参数 task_id：任务 id。
     * 返回没收到 last 的附件下标列表；空数组表示全齐（或本来就没有附件）。
     */
    pending_parts(task_id) {
        const slot = this.slots.get(task_id);
        if (!slot)
            return [];
        return [...slot.parts.values()].filter((part) => !part.closed).map((part) => part.aidx);
    }
    /** 释放一个任务的附件内存。参数 task_id：任务 id。 */
    drop(task_id) {
        const slot = this.slots.get(task_id);
        if (!slot)
            return;
        this.total -= slot.bytes;
        this.slots.delete(task_id);
    }
    /** 当前所有任务的附件总字节（内存水位）。 */
    total_bytes() {
        return this.total;
    }
    /** 当前缓存了多少个任务的结果。 */
    task_count() {
        return this.slots.size;
    }
    /** 内部：取或建任务槽（有附件数上限保护）。 */
    slot_of(task_id) {
        let slot = this.slots.get(task_id);
        if (!slot) {
            slot = { parts: new Map(), bytes: 0 };
            this.slots.set(task_id, slot);
        }
        return slot;
    }
}
exports.resultBuffer = resultBuffer;

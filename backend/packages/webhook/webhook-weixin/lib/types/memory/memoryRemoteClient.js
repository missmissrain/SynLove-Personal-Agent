import { ServiceRpcClient } from '../../../../../../../kernel/transport/ServiceRpcClient.js';
import { service_config } from '../../../../../../../kernel/registry/ServiceCatalog.js';
import { probe } from '../diagnostics/probe.js';
export class MemoryRemoteClient {
    rpc;
    constructor(options = {}){
        this.rpc = new ServiceRpcClient(service_config('plugins', options), 'plugins');
    }
    async memory_statistics() {
        return await this.rpc.admin('stats');
    }
    async clear_memory(target) {
        return await this.rpc.admin('clear', {
            target
        });
    }
    async append(entry) {
        const result = await this.rpc.call('memory_append', {
            entry
        });
        return result.written === true;
    }
    day_key(ts) {
        return new Intl.DateTimeFormat('en-CA', {
            timeZone: 'Asia/Shanghai',
            year: 'numeric',
            month: '2-digit',
            day: '2-digit'
        }).format(new Date(ts));
    }
    async list_days() {
        const days = [];
        const seen = new Set();
        for(let offset = 0;; offset += 100){
            const result = await this.rpc.call('memory_days', {
                limit: 100,
                offset
            });
            if (!Array.isArray(result.days)) throw new Error('memory 日期索引协议无效');
            const page = result.days;
            if (page.some((day)=>seen.has(day.date))) throw new Error('memory 日期分页未前进');
            for (const day of page)seen.add(day.date);
            days.push(...page);
            if (page.length < 100) return days.sort((left, right)=>left.date.localeCompare(right.date));
        }
    }
    async read_summary(date) {
        const result = await this.rpc.call('memory_read', {
            date,
            includeEntries: false
        });
        return typeof result.summary === 'string' && result.summary !== '' ? result.summary : undefined;
    }
    async read_day(date, filter) {
        const day = await this.rpc.call('memory_read', {
            date,
            includeEntries: true
        });
        let entries = Array.isArray(day.entries) ? day.entries : [];
        if (filter?.user_id !== undefined) entries = entries.filter((item)=>item.user_id === filter.user_id);
        if (filter?.session_id !== undefined) entries = entries.filter((item)=>item.session_id === filter.session_id);
        const summary = typeof day.summary === 'string' && day.summary !== '' ? day.summary : undefined;
        return {
            ...summary === undefined ? {} : {
                summary
            },
            entries,
            meta: {
                date: String(day.date ?? date),
                timezone: 'Asia/Shanghai',
                entries: entries.length,
                user_entries: entries.filter((item)=>item.role === 'user').length,
                assistant_entries: entries.filter((item)=>item.role === 'assistant').length,
                updated_at: Number(day.meta.updated_at),
                ...entries.length === 0 ? {} : {
                    first_ts: Math.min(...entries.map((item)=>item.ts)),
                    last_ts: Math.max(...entries.map((item)=>item.ts))
                },
                ...day.meta.summary_updated_at === undefined ? {} : {
                    summary_updated_at: Number(day.meta.summary_updated_at)
                }
            }
        };
    }
    async update_entry(date, entry_id, patch) {
        const result = await this.rpc.call('memory_update_entry', {
            date,
            entryId: entry_id,
            patch
        });
        return result.updated === true;
    }
    async update_attachment_description(date, entry_id, attachment_id, description) {
        const result = await this.rpc.call('memory_update_attachment', {
            date,
            entryId: entry_id,
            attachmentId: attachment_id,
            description
        });
        return result.updated === true;
    }
    async update_summary(date, summary, meta) {
        const result = await this.rpc.call('memory_update_summary', {
            date,
            summary,
            ...meta === undefined ? {} : {
                meta
            }
        });
        return result.updated === true;
    }
    async days_needing_summary(now = Date.now()) {
        const dates = await this.list_days();
        const failures = (await this.rpc.admin('summary-state')).failures;
        const due = [];
        const idle_ms = Math.max(1, Number(process.env.DSH_TIMELINE_IDLE_HOURS ?? '3')) * 3_600_000;
        for (const item of dates){
            if ((failures[item.date] ?? 0) >= 3) continue;
            if (item.last_ts === undefined || now - item.last_ts < idle_ms) continue;
            if ((item.summary_updated_at ?? 0) < item.last_ts) due.push(item.date);
        }
        return due;
    }
    async summarize_due(summarizer, now = Date.now()) {
        const updated = [];
        for (const date of (await this.days_needing_summary(now))){
            try {
                const day = await this.read_day(date);
                const result = await summarizer({
                    date,
                    timezone: 'Asia/Shanghai',
                    entries: day.entries,
                    ...day.summary === undefined ? {} : {
                        previous_summary: day.summary
                    }
                });
                if (!result.text.trim()) throw new Error('摘要正文为空');
                if (await this.update_summary(date, result.text, {
                    model: result.model ?? ''
                })) updated.push(date);
            } catch (error) {
                await this.rpc.admin('summary-state', {
                    date,
                    failed: true
                });
                probe('timeline', 'summary.failed', {
                    date,
                    errorType: error instanceof Error ? error.name : 'unknown'
                });
            }
        }
        return updated;
    }
    async stats() {
        const days = await this.list_days();
        const result = {
            days: days.length,
            entries: days.reduce((sum, day)=>sum + day.entries, 0)
        };
        if (days.length > 0) {
            const first = days[0]?.date;
            const last = days[days.length - 1]?.date;
            if (first !== undefined) result.first_date = first;
            if (last !== undefined) result.last_date = last;
        }
        return result;
    }
    async search(keyword, options = {}) {
        const result = await this.rpc.call('memory_search', {
            keyword,
            limit: options.limit ?? 20,
            ...options.from === undefined ? {} : {
                from: options.from
            },
            ...options.to === undefined ? {} : {
                to: options.to
            },
            ...options.user_id === undefined ? {} : {
                userId: options.user_id
            },
            ...options.session_id === undefined ? {} : {
                sessionId: options.session_id
            }
        });
        const hits = Array.isArray(result.hits) ? result.hits : [];
        return hits.filter((hit)=>options.from === undefined || hit.date >= options.from).filter((hit)=>options.to === undefined || hit.date <= options.to);
    }
    async read_range(from, to, filter) {
        const end = to ?? from;
        const days = await this.list_days();
        const selected = days.map((item)=>item.date).filter((date)=>date >= from && date <= end);
        const result = [];
        for (const date of selected){
            result.push(await this.read_day(date, filter));
        }
        return result;
    }
    async snapshot() {
        const result = await this.rpc.call('graph_snapshot');
        return {
            nodes: Array.isArray(result.nodes) ? result.nodes : [],
            edges: Array.isArray(result.edges) ? result.edges : []
        };
    }
    async ensure_center() {
        await this.rpc.call('graph_ensure_center');
    }
    async upsert_person(person) {
        const result = await this.rpc.call('graph_upsert_person', {
            person
        });
        return result.person;
    }
    async upsert_edge(edge) {
        const result = await this.rpc.call('graph_upsert_edge', {
            edge
        });
        return result.edge;
    }
    async last_update_ms() {
        const result = await this.rpc.call('graph_watermark');
        return typeof result.ts === 'number' ? result.ts : undefined;
    }
    async last_update_ids() {
        const result = await this.rpc.call('graph_watermark');
        return Array.isArray(result.ids) ? result.ids.filter((id)=>typeof id === 'string') : [];
    }
    async set_last_update(ts, ids) {
        await this.rpc.call('graph_watermark', {
            update: {
                ts,
                ids
            }
        });
    }
    async find(name_or_id) {
        const snapshot = await this.snapshot();
        const needle = name_or_id.trim().toLocaleLowerCase().replace(/\s+/g, '');
        return snapshot.nodes.find((node)=>node.id === name_or_id || node.name.toLocaleLowerCase().replace(/\s+/g, '') === needle || (node.aliases ?? []).some((alias)=>alias.toLocaleLowerCase().replace(/\s+/g, '') === needle));
    }
    async nodes() {
        return [
            ...(await this.snapshot()).nodes
        ];
    }
    async edges_from(id) {
        return (await this.snapshot()).edges.filter((edge)=>edge.from === id);
    }
    async edges_to(id) {
        return (await this.snapshot()).edges.filter((edge)=>edge.to === id);
    }
    async attributes(name) {
        return this.find(name);
    }
    async neighborhood(name, options = {}) {
        const snapshot = await this.snapshot();
        const start = await this.find_in_snapshot(snapshot, name);
        if (start === undefined) return [];
        const max_depth = Math.max(1, Math.min(6, options.max_depth ?? 2));
        const nodes = new Map(snapshot.nodes.map((node)=>[
                node.id,
                node
            ]));
        const outgoing = new Map();
        for (const edge of snapshot.edges)outgoing.set(edge.from, [
            ...outgoing.get(edge.from) ?? [],
            edge
        ]);
        const seen = new Map();
        let frontier = [
            start.id
        ];
        for(let depth = 1; depth <= max_depth; depth += 1){
            const next = [];
            for (const id of frontier){
                for (const edge of outgoing.get(id) ?? []){
                    if (edge.to === start.id || seen.has(edge.to)) continue;
                    seen.set(edge.to, {
                        name: nodes.get(edge.to)?.name ?? edge.to,
                        label: edge.label,
                        depth
                    });
                    next.push(edge.to);
                }
            }
            frontier = next;
        }
        return [
            ...seen.values()
        ];
    }
}

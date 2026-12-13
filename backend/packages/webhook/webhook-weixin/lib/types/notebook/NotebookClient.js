import { ServiceRpcClient } from '../../../../../../../kernel/transport/ServiceRpcClient.js';
import { service_config } from '../../../../../../../kernel/registry/ServiceCatalog.js';
export class NotebookClient {
    rpc;
    constructor(rpc){
        this.rpc = rpc ?? new ServiceRpcClient(service_config('plugins'), 'plugins');
    }
    async call(operation, params = {}) {
        return await this.rpc.call('notebook_call', {
            operation,
            params
        });
    }
    async entries() {
        return (await this.call('notebook_entries')).entries;
    }
    async append(input) {
        return (await this.call('notebook_append', {
            ...input
        })).entry;
    }
    async get(id) {
        return (await this.call('notebook_get', {
            id
        })).entry ?? undefined;
    }
    async recent(days, now, limit = 8) {
        return (await this.call('notebook_recent', {
            days,
            now,
            limit
        })).entries;
    }
    async search(query, now, limit = 8) {
        return (await this.call('notebook_search', {
            query,
            now,
            limit
        })).entries;
    }
    async unread(days, now) {
        return (await this.call('notebook_unread', {
            days,
            now
        })).entries;
    }
    async mark_mentioned(ids, at) {
        await this.call('notebook_mark_mentioned', {
            ids: [
                ...ids
            ],
            now: at
        });
    }
    async state() {
        return await this.call('notebook_state');
    }
    async set_state(patch) {
        await this.call('notebook_set_state', {
            patch
        });
    }
    static fresh(entry, now) {
        return now - entry.created_at <= entry.fresh_hours * 3_600_000;
    }
    static age_hours(entry, now) {
        return Math.max(0, Math.round((now - entry.created_at) / 3_600_000));
    }
}
let shared_instance;
export function shared_notebook() {
    shared_instance ??= new NotebookClient();
    return shared_instance;
}

import { service_config } from '../../../../../../kernel/registry/ServiceCatalog.js';
import { ServiceRpcClient } from '../../../../../../kernel/transport/ServiceRpcClient.js';
function normalize_row(row) {
    return {
        ...row,
        ...typeof row.msg_id === 'string' ? {
            msgId: row.msg_id
        } : {},
        ...Array.isArray(row.sent_parts) ? {
            sent_parts: row.sent_parts
        } : {
            sent_parts: []
        }
    };
}
export class QqStateRemoteClient {
    rpc;
    constructor(options = {}){
        const cfg = service_config('facts', options);
        this.rpc = new ServiceRpcClient({ ...cfg, base_url: cfg.base_url.replace(/\/v1$/, '') + '/v1/facts/channels/qq' }, 'facts');
    }
    async enqueue(reply) {
        return normalize_row((await this.rpc.call('qq_enqueue', {
            reply
        })).outbox);
    }
    async list_pending(limit = 1024) {
        const rows = (await this.rpc.call('qq_list_pending', {
            limit
        })).outbox;
        return Array.isArray(rows) ? rows.map((row)=>normalize_row(row)) : [];
    }
    async mark_part_sent(id, index) {
        await this.rpc.call('qq_mark_part_sent', {
            id,
            index
        });
    }
    async mark_sent(id) {
        await this.rpc.call('qq_mark_sent', {
            id
        });
    }
    async mark_failed(id, error, next_at, terminal) {
        await this.rpc.call('qq_mark_failed', {
            id,
            error,
            nextAt: next_at,
            terminal
        });
    }
    async delivery_status(id) {
        return (await this.rpc.call('qq_get', { id })).delivery;
    }
    async acquire_lease(input) {
        return (await this.rpc.call('qq_acquire_lease', input)).acquired === true;
    }
    async heartbeat_lease(owner_id) {
        return (await this.rpc.call('qq_heartbeat_lease', {
            ownerId: owner_id
        })).updated === true;
    }
    async release_lease(owner_id) {
        await this.rpc.call('qq_release_lease', {
            ownerId: owner_id
        });
    }
}

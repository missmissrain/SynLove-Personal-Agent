import { ServiceRpcClient } from '../../../../../../../kernel/transport/ServiceRpcClient.js';
import { service_config } from '../../../../../../../kernel/registry/ServiceCatalog.js';
export class StateRemoteClient {
    rpc;
    constructor(options = {}){
        const cfg = service_config('facts', options);
        this.rpc = new ServiceRpcClient({
            ...cfg,
            base_url: cfg.base_url.replace(/\/v1$/, '') + '/v1/facts/channels/weixin'
        }, 'facts');
    }
    close() {}
    async get_cursor() {
        return String((await this.rpc.call('state_get_cursor')).cursor ?? '');
    }
    async set_cursor(cursor) {
        await this.rpc.call('state_set_cursor', {
            cursor
        });
    }
    async get_session_id(user_id) {
        const value = (await this.rpc.call('state_get_session', {
            userId: user_id
        })).sessionId;
        return typeof value === 'string' ? value : undefined;
    }
    async set_session_id(user_id, session_id) {
        await this.rpc.call('state_set_session', {
            userId: user_id,
            sessionId: session_id
        });
    }
    async get_meta(key) {
        const value = (await this.rpc.call('state_get_meta', {
            key
        })).value;
        return typeof value === 'string' ? value : undefined;
    }
    async set_meta(key, value) {
        await this.rpc.call('state_set_meta', {
            key,
            value
        });
    }
    async list_meta_prefix(prefix) {
        const items = (await this.rpc.call('state_list_meta_prefix', {
            prefix
        })).items;
        return Array.isArray(items) ? items : [];
    }
    async delete_meta(key) {
        await this.rpc.call('state_delete_meta', {
            key
        });
    }
    async session_id_for(user_id) {
        return String((await this.rpc.call('state_session_id_for', {
            userId: user_id
        })).sessionId ?? `weixin-${user_id}`);
    }
    async context_epoch(user_id) {
        return Number((await this.rpc.call('state_context_epoch', {
            userId: user_id
        })).epoch ?? 0);
    }
    async bump_context_epoch(user_id) {
        return Number((await this.rpc.call('state_bump_context_epoch', {
            userId: user_id
        })).epoch ?? 0);
    }
    async clear_session_id(user_id) {
        await this.rpc.call('state_clear_session', {
            userId: user_id
        });
    }
    async list_users() {
        const users = (await this.rpc.call('state_list_users')).users;
        return Array.isArray(users) ? users.filter((item)=>typeof item === 'string') : [];
    }
    async clear_queue() {
        return Number((await this.rpc.call('state_clear_queue')).removed ?? 0);
    }
    async snapshot() {
        return this.rpc.call('state_snapshot');
    }
    async put_delivery_if_absent(record) {
        return (await this.rpc.call('state_put_delivery', {
            record
        })).first === true;
    }
    async get_delivery(delivery_id) {
        return (await this.rpc.call('state_get_delivery', {
            deliveryId: delivery_id
        })).delivery ?? undefined;
    }
    async delivery_context_token(delivery_id) {
        const value = (await this.rpc.call('state_delivery_context_token', {
            deliveryId: delivery_id
        })).contextToken;
        return typeof value === 'string' ? value : undefined;
    }
    async update_delivery(delivery_id, status, patch) {
        return (await this.rpc.call('state_update_delivery', {
            deliveryId: delivery_id,
            status,
            patch
        })).updated === true;
    }
    async list_unfinished_deliveries(limit = 200) {
        const rows = (await this.rpc.call('state_list_unfinished_deliveries', {
            limit
        })).deliveries;
        return Array.isArray(rows) ? rows : [];
    }
    async batch_committable(delivery_ids) {
        return (await this.rpc.call('state_batch_committable', {
            deliveryIds: [
                ...delivery_ids
            ]
        })).committable === true;
    }
    async latest_user_id() {
        const value = (await this.rpc.call('state_latest_user')).userId;
        return typeof value === 'string' ? value : undefined;
    }
    async enqueue_outbox(input) {
        return (await this.rpc.call('state_enqueue_outbox', {
            input
        })).outbox;
    }
    async next_outbox(session_id, now) {
        return (await this.rpc.call('state_next_outbox', {
            sessionId: session_id,
            ...now === undefined ? {} : {
                now
            }
        })).outbox ?? undefined;
    }
    async next_outbox_per_session(now) {
        const rows = (await this.rpc.call('state_next_outbox_per_session', now === undefined ? {} : {
            now
        })).outbox;
        return Array.isArray(rows) ? rows : [];
    }
    async list_pending_outbox(limit = 500) {
        const rows = (await this.rpc.call('state_list_pending_outbox', {
            limit
        })).outbox;
        return Array.isArray(rows) ? rows : [];
    }
    async get_outbox(outbound_id) {
        return (await this.rpc.call('state_get_outbox', {
            outboundId: outbound_id
        })).outbox ?? undefined;
    }
    async mark_outbox_sending(outbound_id) {
        await this.rpc.call('state_mark_outbox_sending', {
            outboundId: outbound_id
        });
    }
    async mark_outbox_sent(outbound_id) {
        await this.rpc.call('state_mark_outbox_sent', {
            outboundId: outbound_id
        });
    }
    async mark_outbox_failed(outbound_id, status, error, next_retry_at) {
        await this.rpc.call('state_mark_outbox_failed', {
            outboundId: outbound_id,
            status,
            error,
            ...next_retry_at === undefined ? {} : {
                nextRetryAt: next_retry_at
            }
        });
    }
    async mark_outbox_part_sent(outbound_id, index) {
        await this.rpc.call('state_mark_outbox_part_sent', {
            outboundId: outbound_id,
            index
        });
    }
    async parked_results(limit = 20) {
        const rows = (await this.rpc.call('state_parked_results', {
            limit
        })).results;
        return Array.isArray(rows) ? rows : [];
    }
    async prune_parked_results(max_age_ms, now) {
        const result = await this.rpc.call('state_prune_parked_results', {
            maxAgeMs: max_age_ms,
            ...now === undefined ? {} : {
                now
            }
        });
        return Number(result.removed ?? 0);
    }
    async trim_pending_notices(session_id, keep = 3) {
        const result = await this.rpc.call('state_trim_pending_notices', {
            sessionId: session_id,
            keep
        });
        return Number(result.removed ?? 0);
    }
    async bind_turn_context(input) {
        await this.rpc.call('state_bind_turn_context', {
            input
        });
    }
    async get_turn_context(session_id, turn) {
        return (await this.rpc.call('state_get_turn_context', {
            sessionId: session_id,
            turn
        })).context ?? undefined;
    }
    async latest_delivery_for_session(session_id) {
        return (await this.rpc.call('state_latest_delivery_for_session', {
            sessionId: session_id
        })).delivery ?? undefined;
    }
    async prune_turn_context(session_id, keep = 20) {
        await this.rpc.call('state_prune_turn_context', {
            sessionId: session_id,
            keep
        });
    }
    async get_lease() {
        return (await this.rpc.call('state_get_lease')).lease ?? undefined;
    }
    async try_acquire_lease(input) {
        return (await this.rpc.call('state_try_acquire_lease', {
            input
        })).acquired === true;
    }
    async heartbeat_lease(owner_id) {
        return (await this.rpc.call('state_heartbeat_lease', {
            ownerId: owner_id
        })).updated === true;
    }
    async release_lease(owner_id) {
        await this.rpc.call('state_release_lease', {
            ownerId: owner_id
        });
    }
}

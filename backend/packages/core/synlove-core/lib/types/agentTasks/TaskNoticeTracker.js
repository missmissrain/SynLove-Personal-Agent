export class TaskNoticeTracker {
    runtime;
    constructor(runtime){
        this.runtime = runtime;
    }
    record_queued(taskId, receipt) {
        this.runtime.store.save_notice_delivery(taskId, receipt, 'queued');
    }
    get_delivery(taskId) {
        return this.runtime.store.get_notice_delivery(taskId);
    }
    async refresh_delivery() {
        const rows = this.runtime.store.list_pending_notice_deliveries(Date.now() - 86400000);
        for (const row of rows){
            if (this.runtime.stopped) break;
            const task = {
                ...row,
                origin: JSON.parse(row.origin)
            };
            const handler = this.runtime.channels.get(task.origin.channel);
            if (!handler?.delivery_status) continue;
            try {
                this.runtime.assert_owner();
                const receipt = row.receipt ?? await handler.send(task, task.notice);
                const value = await handler.delivery_status(receipt, task);
                const status = value?.status ?? 'missing';
                this.runtime.assert_owner();
                this.runtime.store.save_notice_delivery(task.id, receipt, status, value?.error ?? null);
                if (status !== row.deliveryStatus) this.runtime.log_event('notice.delivery', {
                    taskId: task.id,
                    receipt,
                    status
                });
            } catch (error) {
                this.runtime.log_event('notice.delivery_deferred', {
                    taskId: task.id,
                    error: String(error).slice(0, 160)
                });
            }
        }
    }
}

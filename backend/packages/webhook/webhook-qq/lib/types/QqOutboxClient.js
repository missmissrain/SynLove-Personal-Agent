import { ChannelConnectorClient } from '../../../../../../kernel/transport/ChannelConnectorClient.js';
export class QqOutboxClient {
    rpc;
    constructor(base){
        this.rpc = new ChannelConnectorClient(base);
    }
    async enqueue_reply(reply) {
        const value = await this.rpc.call('qq.enqueue', {
            reply
        });
        if (typeof value?.id !== 'string' || !value.id) throw new Error('QQ出站入队回执无效');
        return value.id;
    }
    delivery_status(id) {
        return this.rpc.call('qq.delivery_status', {
            id
        });
    }
}

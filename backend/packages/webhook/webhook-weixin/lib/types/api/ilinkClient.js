import { ChannelConnectorClient } from '../../../../../../../kernel/transport/ChannelConnectorClient.js';
export class IlinkClient {
    rpc;
    constructor(options){
        if (!/^[a-f0-9]{64}$/.test(options.token) || options.fetch_impl) throw new Error('Core只能使用Channels提供的脱敏连接器配置');
        this.rpc = new ChannelConnectorClient(options.base_url);
    }
    get_updates(cursor, signal) {
        return this.rpc.call('weixin.get_updates', {
            cursor
        }, signal, 50_000);
    }
    send_message_with_retry(input, signal) {
        return this.rpc.call('weixin.send_message_with_retry', {
            ...input
        }, signal);
    }
    notify_start(signal) {
        return this.rpc.call('weixin.notify_start', {}, signal);
    }
    notify_stop(signal) {
        return this.rpc.call('weixin.notify_stop', {}, signal);
    }
    async download_media(media, signal) {
        const value = await this.rpc.call('weixin.download_media', {
            ...media
        }, signal);
        if (typeof value?.dataBase64 !== 'string') throw new Error('Channels媒体响应无效');
        const data = Buffer.from(value.dataBase64, 'base64');
        if (data.toString('base64') !== value.dataBase64) throw new Error('Channels媒体编码无效');
        return data;
    }
    send_image(input, signal) {
        const { data, ...rest } = input;
        return this.rpc.call('weixin.send_image', {
            ...rest,
            dataBase64: Buffer.from(data).toString('base64')
        }, signal);
    }
}

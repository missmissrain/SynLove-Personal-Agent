import { readFile } from 'node:fs/promises';
import { basename } from 'node:path';
import { ChannelConnectorClient } from '../../../../../../kernel/transport/ChannelConnectorClient.js';
export class QqChannelSender {
    rpc;
    constructor(base, marker){
        if (marker !== 'synlove-channel-proxy') throw new Error('QQ必须使用Channels脱敏启动配置');
        this.rpc = new ChannelConnectorClient(base);
    }
    async send_text(target, text, msgId, progress) {
        try {
            const result = await this.rpc.call('qq.send_text', {
                target,
                text,
                msgId,
                sentParts: progress?.sent_parts || [],
                receiptId: progress?.receiptId
            });
            if (typeof result?.ok !== 'boolean' || ![
                'passive',
                'active'
            ].includes(result.mode) || !Array.isArray(result.sentParts)) throw new Error('QQ投递回执无效');
            for (const index of result.sentParts){
                if (!Number.isSafeInteger(index) || index < 0) throw new Error('QQ分段回执无效');
                if (!progress?.sent_parts.includes(index)) progress?.on_sent(index);
            }
            return result;
        } catch (error) {
            return {
                ok: false,
                mode: msgId ? 'passive' : 'active',
                error: error instanceof Error ? error.name : 'Error'
            };
        }
    }
    async send_media(target, file, msgId) {
        try {
            const data = await readFile(file);
            return await this.rpc.call('qq.send_media', {
                target,
                msgId,
                fileName: basename(file),
                dataBase64: data.toString('base64')
            });
        } catch (error) {
            return {
                ok: false,
                mode: msgId ? 'passive' : 'active',
                error: error instanceof Error ? error.name : 'Error'
            };
        }
    }
}

// 功能：公共内核运行产物；由同名TypeScript源码生成。
export function service_config(service, options = {}) {
    if (![
        'core',
        'plugins',
        'memory',
        'facts',
        'channels',
        'modelhub',
        'proactive'
    ].includes(service)) throw new Error(`未知服务登记：${service}`);
    const prefix = `SYNLOVE_${service.toUpperCase()}`;
    const base_url = options.base_url ?? process.env[`${prefix}_BASE_URL`];
    if (!base_url) throw new Error(`${service} 缺少服务目录注入地址`);
    const url = new URL(base_url);
    if (![
        'http:',
        'https:'
    ].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
        throw new Error(`${service} 服务地址无效`);
    }
    return {
        base_url: base_url.replace(/\/+$/, ''),
        api_key: options.api_key ?? process.env[`${prefix}_API_KEY`] ?? '',
        timeout_ms: options.timeout_ms ?? 30_000
    };
}

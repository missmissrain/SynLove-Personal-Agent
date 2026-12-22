/** 功能：Hub HTTP与WebSocket监听。实现：仅供 TerminalRelay Hub 内部调用；注册参数沿用本模块配置，缺省值由 Hub 配置统一提供。 */
"use strict";
/**
 * Hub 的对外服务：HTTP API + 两条 WebSocket 通道 + OpenAI 兼容层。
 *
 * 负责的功能：
 * - 起一个 Node 原生 http server（不引框架，VPS 上依赖最少）与两个 WebSocketServer；
 * - 路由表：
 *     GET  /health                       健康检查（不需要令牌，给探活用）
 *     GET  /v1/capabilities              当前在线的能力与容量
 *     GET  /v1/nodes                     节点列表
 *     POST /v1/nodes/:id/drain           让节点停止接新活（滚动升级）
 *     POST /v1/tasks                     提交任务（202 + 任务视图）
 *     GET  /v1/tasks                     任务列表（?status=&capability=&limit=）
 *     GET  /v1/tasks/:id                 任务详情
 *     GET  /v1/tasks/:id/result          结果（payload + 附件元信息）
 *     GET  /v1/tasks/:id/attachments/:n  下载第 n 个附件（TTS 音频等）
 *     POST /v1/tasks/:id/cancel          取消
 *     POST /v1/chat/completions          OpenAI 兼容（支持 stream）
 *     POST /v1/audio/speech              OpenAI 兼容 TTS（回音频字节）
 *     POST /v1/audio/transcriptions      OpenAI 兼容 ASR（multipart 或裸音频）
 *   WS   /ws/node                        节点长连接（hello + 心跳 + 派单）
 *   WS   /v1/events                      订阅任务/节点事件
 * - `wait_for_task`：把「异步任务」桥接成「同步等待」，给 OpenAI 兼容层用（带超时）。
 *
 * 鉴权：除 /health 外全部要 Bearer token（或 ?token=）；WS 在 upgrade 阶段就校验。
 *
 * 注册参数（构造）：
 *   config  hub_config
 *   log     logger 实例
 */
var __importDefault = (this && this.__importDefault) || function (mod) {
    return (mod && mod.__esModule) ? mod : { "default": mod };
};
Object.defineProperty(exports, "__esModule", { value: true });
exports.hubServer = void 0;
const node_fs_1 = __importDefault(require("node:fs"));
const node_http_1 = __importDefault(require("node:http"));
const node_https_1 = __importDefault(require("node:https"));
const ws_1 = require("ws");
const httpUtils_1 = require("../common/httpUtils");
const multipart_1 = require("../common/multipart");
const relayHub_1 = require("./relayHub");
const configLoader_1 = require("../common/configLoader");
class hubServer {
    hub;
    config;
    log;
    server;
    node_wss;
    client_wss;
    sockets = new Set();
    constructor(config, log) {
        this.config = config;
        this.log = log;
        this.hub = new relayHub_1.relayHub(config, log);
        this.node_wss = new ws_1.WebSocketServer({ noServer: true, maxPayload: 8 * 1024 * 1024 });
        this.client_wss = new ws_1.WebSocketServer({ noServer: true, maxPayload: 1024 * 1024 });
        this.server = this.create_server();
        this.server.on('upgrade', (req, socket, head) => this.handle_upgrade(req, socket, head));
        this.server.on('connection', (socket) => {
            this.sockets.add(socket);
            socket.on('close', () => this.sockets.delete(socket));
        });
        this.server.on('clientError', (_error, socket) => {
            try {
                socket.end('HTTP/1.1 400 Bad Request\r\n\r\n');
            }
            catch {
                /* ignore */
            }
        });
    }
    /**
     * 建 HTTP 或 HTTPS 服务。
     * 无参数；读配置里的 tlsCertFile / tlsKeyFile：两者都非空就用 https，否则用 http。
     * 这样同一份代码在本地明文调试、在公网直接终止 TLS，不需要额外反代。
     */
    create_server() {
        const handler = (req, res) => {
            void this.handle_http(req, res);
        };
        if (!this.is_tls())
            return node_http_1.default.createServer(handler);
        const key = node_fs_1.default.readFileSync(this.config.tlsKeyFile);
        const cert = node_fs_1.default.readFileSync(this.config.tlsCertFile);
        return node_https_1.default.createServer({ key, cert }, handler);
    }
    /** 是否启用 TLS。无参数；返回 tlsCertFile 与 tlsKeyFile 是否都已配置。 */
    is_tls() {
        return Boolean(this.config.tlsCertFile && this.config.tlsKeyFile);
    }
    /** 对外协议前缀（http / https）。无参数。 */
    scheme() {
        return this.is_tls() ? 'https' : 'http';
    }
    /**
     * 启动服务。
     * 参数 port：覆盖配置里的端口（传 0 表示让系统随机分配，冒烟测试用）。
     * 返回实际监听地址。
     */
    async start(port) {
        this.validate_config();
        const listen_port = port ?? this.config.port;
        await new Promise((resolve, reject) => {
            const on_error = (error) => reject(error);
            this.server.once('error', on_error);
            this.server.listen(listen_port, this.config.host, () => {
                this.server.removeListener('error', on_error);
                resolve();
            });
        });
        const address = this.server.address();
        const actual = typeof address === 'object' && address ? address.port : listen_port;
        this.hub.start_timers();
        const scheme = this.scheme();
        this.log.info(`Hub 监听 ${this.config.host}:${actual}（${scheme.toUpperCase()}，心跳 ${this.config.heartbeatSeconds}s，超时 ${this.config.heartbeatTimeoutSeconds}s）`);
        if (!this.config.token || this.config.token === configLoader_1.DEFAULT_TOKEN) {
            this.log.warn('正在使用默认令牌，部署到公网前务必设置 RELAY_TOKEN 或改 config/hub.json');
        }
        return { host: this.config.host, port: actual };
    }
    /** 无参数；公网监听前校验令牌和 TLS，避免绕过命令行入口直接创建明文 Hub。 */
    validate_config() {
        const host = String(this.config.host || '');
        const local = ['127.0.0.1', 'localhost', '::1'].includes(host);
        const token = String(this.config.token || '');
        if (!token || (!local && (token === configLoader_1.DEFAULT_TOKEN || token.length < 32)))
            throw new Error('公网 Hub 必须配置独立令牌');
        if (!local && !this.is_tls())
            throw new Error('公网 Hub 必须配置 TLS 证书与私钥');
    }
    /** 停止服务：先让 hub 关连接，再关 http 与残留 socket。 */
    async stop() {
        this.hub.stop();
        await new Promise((resolve) => {
            this.server.close(() => resolve());
        });
        for (const socket of this.sockets) {
            try {
                socket.destroy();
            }
            catch {
                /* ignore */
            }
        }
        this.sockets.clear();
        this.node_wss.close();
        this.client_wss.close();
        this.log.info('Hub 已停止');
    }
    // ---------------------------------------------------------------- WS upgrade
    /**
     * 处理 upgrade：校验令牌并分派到节点通道或订阅通道。
     * 参数 req/socket/head：Node 原生三件套。
     */
    handle_upgrade(req, socket, head) {
        const { pathname, query } = (0, httpUtils_1.parse_url)(req);
        if (!(0, httpUtils_1.token_ok)(req, query, this.config.token)) {
            this.log.warn(`拒绝 WS 升级（令牌不匹配）：${pathname} from ${(0, httpUtils_1.client_ip)(req)}`);
            try {
                socket.write('HTTP/1.1 401 Unauthorized\r\nConnection: close\r\n\r\n');
                socket.destroy();
            }
            catch {
                /* ignore */
            }
            return;
        }
        if (pathname === '/ws/node') {
            this.node_wss.handleUpgrade(req, socket, head, (ws) => {
                this.hub.attach_node(ws, (0, httpUtils_1.client_ip)(req));
            });
            return;
        }
        if (pathname === '/v1/events') {
            this.client_wss.handleUpgrade(req, socket, head, (ws) => {
                this.hub.attach_client(ws, (0, httpUtils_1.client_ip)(req));
            });
            return;
        }
        try {
            socket.write('HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n');
            socket.destroy();
        }
        catch {
            /* ignore */
        }
    }
    // ---------------------------------------------------------------- HTTP 路由
    /**
     * HTTP 总入口（所有异常都在这里兜住，绝不让请求把进程打崩）。
     * 参数 req/res：Node 原生对象。
     */
    async handle_http(req, res) {
        const { pathname, query } = (0, httpUtils_1.parse_url)(req);
        const method = (req.method || 'GET').toUpperCase();
        try {
            if (pathname === '/health') {
                (0, httpUtils_1.send_json)(res, 200, { ok: !this.hub.is_stopped(), ...this.hub.stats() });
                return;
            }
            if (pathname === '/' && method === 'GET') {
                (0, httpUtils_1.send_json)(res, 200, {
                    service: 'synlove-relay',
                    docs: ['/health', '/v1/capabilities', '/v1/nodes', '/v1/tasks', '/v1/chat/completions', '/v1/audio/speech', '/v1/audio/transcriptions'],
                });
                return;
            }
            if (!(0, httpUtils_1.token_ok)(req, query, this.config.token)) {
                (0, httpUtils_1.send_error)(res, 401, 'unauthorized', '缺少或错误的访问令牌');
                return;
            }
            // GET /v1/capabilities
            if (pathname === '/v1/capabilities' && method === 'GET') {
                (0, httpUtils_1.send_json)(res, 200, { capabilities: this.hub.nodes.capabilities_online() });
                return;
            }
            // GET /v1/nodes
            if (pathname === '/v1/nodes' && method === 'GET') {
                (0, httpUtils_1.send_json)(res, 200, { nodes: this.hub.nodes.snapshot() });
                return;
            }
            // POST /v1/nodes/:id/drain
            const drain = /^\/v1\/nodes\/([^/]+)\/drain$/.exec(pathname);
            if (drain && method === 'POST') {
                const node_id = decodeURIComponent(drain[1]);
                const conn = this.hub.nodes.get(node_id);
                if (!conn) {
                    (0, httpUtils_1.send_error)(res, 404, 'node_not_found', `节点 ${node_id} 不在线`);
                    return;
                }
                const body = await (0, httpUtils_1.read_json)(req, 64 * 1024).catch(() => ({}));
                const on = body.on !== false;
                this.hub.nodes.mark_drain(node_id, on);
                try {
                    conn.ws.send(JSON.stringify({ type: 'drain', on }));
                }
                catch {
                    /* ignore */
                }
                this.log.info(`节点 ${node_id} 排水状态 → ${on ? '排水' : '接活'}`);
                (0, httpUtils_1.send_json)(res, 200, { ok: true, nodeId: node_id, draining: on });
                return;
            }
            // POST /v1/tasks
            if (pathname === '/v1/tasks' && method === 'POST') {
                await this.handle_create_task(req, res);
                return;
            }
            // GET /v1/tasks
            if (pathname === '/v1/tasks' && method === 'GET') {
                const tasks = this.hub.tasks.list({
                    status: query.get('status') || undefined,
                    capability: query.get('capability') || undefined,
                    nodeId: query.get('nodeId') || undefined,
                }, Number(query.get('limit')) || 50);
                (0, httpUtils_1.send_json)(res, 200, { tasks });
                return;
            }
            // POST /v1/tasks/:id/cancel
            const cancel = /^\/v1\/tasks\/([^/]+)\/cancel$/.exec(pathname);
            if (cancel && method === 'POST') {
                const view = this.hub.cancel_task(decodeURIComponent(cancel[1]));
                if (!view) {
                    (0, httpUtils_1.send_error)(res, 404, 'task_not_found', '任务不存在');
                    return;
                }
                (0, httpUtils_1.send_json)(res, 200, view);
                return;
            }
            // GET /v1/tasks/:id/attachments/:aidx
            const attachment = /^\/v1\/tasks\/([^/]+)\/attachments\/(\d+)$/.exec(pathname);
            if (attachment && method === 'GET') {
                const task_id = decodeURIComponent(attachment[1]);
                const aidx = Number(attachment[2]);
                const part = this.hub.buffer.get(task_id, aidx);
                if (!part) {
                    (0, httpUtils_1.send_error)(res, 404, 'attachment_not_found', '附件不存在或已过期');
                    return;
                }
                (0, httpUtils_1.send_bytes)(res, 200, part.mimeType, part.buffer);
                return;
            }
            // GET /v1/tasks/:id/result
            const result = /^\/v1\/tasks\/([^/]+)\/result$/.exec(pathname);
            if (result && method === 'GET') {
                const view = this.hub.get_task(decodeURIComponent(result[1]));
                if (!view) {
                    (0, httpUtils_1.send_error)(res, 404, 'task_not_found', '任务不存在');
                    return;
                }
                (0, httpUtils_1.send_json)(res, 200, view);
                return;
            }
            // GET /v1/tasks/:id
            const detail = /^\/v1\/tasks\/([^/]+)$/.exec(pathname);
            if (detail && method === 'GET') {
                const view = this.hub.get_task(decodeURIComponent(detail[1]));
                if (!view) {
                    (0, httpUtils_1.send_error)(res, 404, 'task_not_found', '任务不存在');
                    return;
                }
                (0, httpUtils_1.send_json)(res, 200, view);
                return;
            }
            // POST /v1/chat/completions
            if (pathname === '/v1/chat/completions' && method === 'POST') {
                await this.handle_chat(req, res);
                return;
            }
            // POST /v1/audio/speech
            if (pathname === '/v1/audio/speech' && method === 'POST') {
                await this.handle_speech(req, res);
                return;
            }
            // POST /v1/audio/transcriptions
            if (pathname === '/v1/audio/transcriptions' && method === 'POST') {
                await this.handle_transcription(req, res);
                return;
            }
            (0, httpUtils_1.send_error)(res, 404, 'not_found', `没有这个接口：${method} ${pathname}`);
        }
        catch (error) {
            const message = error.message || 'unknown';
            if (message === 'body_too_large') {
                // 统一用 payload_too_large，和 Content-Length 预检查那条路保持一致
                (0, httpUtils_1.send_error)(res, 413, 'payload_too_large', `请求体超过上限 ${Math.round(this.config.maxUploadBytes / 1048576)}MB`);
                return;
            }
            if (message === 'invalid_json') {
                (0, httpUtils_1.send_error)(res, 400, 'invalid_json', '请求体不是合法 JSON');
                return;
            }
            this.log.error(`处理 ${method} ${pathname} 失败：${message}`);
            if (!res.headersSent) {
                (0, httpUtils_1.send_error)(res, 500, 'internal_error', message);
            }
            else {
                try {
                    res.end();
                }
                catch {
                    /* ignore */
                }
            }
        }
    }
    /**
     * POST /v1/tasks：提交任务。
     * 参数 req/res：HTTP 对象。
     * 支持两种请求体：
     *   - application/json：{capability, input, meta, timeoutMs}（不带上行文件）；
     *   - multipart/form-data：capability / input(JSON 字符串) / meta(JSON 字符串) / timeoutMs
     *     + 一到多个文件字段（字段名随意，都当成上行附件，按出现顺序编号）。
     * 有了 multipart 这一路，图片、任意二进制都能推到节点，不再只限于 ASR 音频。
     */
    async handle_create_task(req, res) {
        const content_type = String(req.headers['content-type'] || '');
        let body = {};
        let uploads = [];
        if (content_type.toLowerCase().includes('multipart/form-data')) {
            if ((0, httpUtils_1.reject_if_too_large)(req, res, this.config.maxUploadBytes, 'multipart 请求体'))
                return;
            const boundary = (0, multipart_1.read_boundary)(content_type);
            if (!boundary) {
                (0, httpUtils_1.send_error)(res, 400, 'invalid_request', 'multipart 缺少 boundary');
                return;
            }
            const raw = await (0, httpUtils_1.read_body)(req, this.config.maxUploadBytes);
            const parsed = (0, multipart_1.parse_multipart)(raw, boundary);
            const parse_json_field = (text) => {
                if (!text)
                    return {};
                try {
                    const value = JSON.parse(text);
                    return value && typeof value === 'object' ? value : {};
                }
                catch {
                    throw new Error(`字段不是合法 JSON：${text.slice(0, 80)}`);
                }
            };
            try {
                body = { ...parse_json_field(parsed.fields.input || '') };
                const meta = parse_json_field(parsed.fields.meta || '');
                if (Object.keys(meta).length)
                    body.meta = meta;
                if (parsed.fields.capability)
                    body.capability = parsed.fields.capability;
                if (parsed.fields.timeoutMs)
                    body.timeoutMs = Number(parsed.fields.timeoutMs);
            }
            catch (error) {
                (0, httpUtils_1.send_error)(res, 400, 'invalid_request', error.message);
                return;
            }
            uploads = parsed.files.map((file) => ({
                mimeType: file.contentType || 'application/octet-stream',
                kind: 'file',
                data: file.data,
            }));
        }
        else {
            body = await (0, httpUtils_1.read_json)(req, 4 * 1024 * 1024);
        }
        const capability = typeof body.capability === 'string' ? body.capability.trim() : '';
        if (!capability) {
            (0, httpUtils_1.send_error)(res, 400, 'invalid_request', '缺少 capability（例如 chat / tts / asr）');
            return;
        }
        // 能力目录明确不存在或当前没有空闲节点时直接失败，避免未知任务排队到超时。
        if (!this.hub.capability_online(capability)) {
            (0, httpUtils_1.send_error)(res, 503, 'capability_offline', `当前没有在线的 ${capability} 节点`);
            return;
        }
        const timeout_ms = Number.isFinite(body.timeoutMs) ? Number(body.timeoutMs) : undefined;
        const { view, dispatched } = this.hub.create_task({
            capability,
            input: body.input && typeof body.input === 'object' ? body.input : {},
            meta: body.meta && typeof body.meta === 'object' ? body.meta : undefined,
        }, uploads, timeout_ms);
        this.log.info(`HTTP 提交任务 ${view.id}（${capability}，上行 ${uploads.length} 个附件）${dispatched ? ' 已派单' : ' 排队中'}`);
        (0, httpUtils_1.send_json)(res, 202, view);
    }
    /**
     * POST /v1/chat/completions：OpenAI 兼容对话（支持 stream）。
     * 参数 req/res：HTTP 对象。
     */
    async handle_chat(req, res) {
        const body = await (0, httpUtils_1.read_json)(req, 8 * 1024 * 1024);
        if (!Array.isArray(body.messages) || !body.messages.length) {
            (0, httpUtils_1.send_error)(res, 400, 'invalid_request', 'messages 必须是非空数组');
            return;
        }
        if (!this.has_capability('chat')) {
            (0, httpUtils_1.send_error)(res, 503, 'capability_offline', '当前没有在线的 chat 节点');
            return;
        }
        const model = typeof body.model === 'string' && body.model ? body.model : 'default';
        const stream = Boolean(body.stream);
        const created = Math.floor(Date.now() / 1000);
        const { task } = this.hub.create_task({
            capability: 'chat',
            input: {
                messages: body.messages,
                model,
                temperature: body.temperature,
                top_p: body.top_p,
                max_tokens: body.max_tokens,
                stop: body.stop,
                stream,
            },
            meta: { source: 'openai.chat' },
        }, [], Number.isFinite(body.timeoutMs) ? Number(body.timeoutMs) : undefined);
        const timeout_ms = Number.isFinite(body.timeoutMs) ? Number(body.timeoutMs) : this.config.taskTimeoutSeconds * 1000;
        const chunk_id = `chatcmpl-${task.id}`;
        if (stream) {
            (0, httpUtils_1.send_sse_headers)(res);
            (0, httpUtils_1.send_sse)(res, {
                id: chunk_id,
                object: 'chat.completion.chunk',
                created,
                model,
                choices: [{ index: 0, delta: { role: 'assistant', content: '' }, finish_reason: null }],
            });
            let broken = false;
            try {
                const final = await this.wait_for_task(task.id, timeout_ms, (event) => {
                    if (event.delta) {
                        (0, httpUtils_1.send_sse)(res, {
                            id: chunk_id,
                            object: 'chat.completion.chunk',
                            created,
                            model,
                            choices: [{ index: 0, delta: { content: event.delta }, finish_reason: null }],
                        });
                    }
                });
                if (final.status === 'done') {
                    (0, httpUtils_1.send_sse)(res, {
                        id: chunk_id,
                        object: 'chat.completion.chunk',
                        created,
                        model,
                        choices: [{ index: 0, delta: {}, finish_reason: 'stop' }],
                    });
                }
                else {
                    (0, httpUtils_1.send_sse)(res, { error: { code: final.status, message: final.error || '任务未完成' } });
                }
            }
            catch (error) {
                broken = true;
                (0, httpUtils_1.send_sse)(res, { error: { code: 'stream_failed', message: error.message } });
            }
            finally {
                (0, httpUtils_1.send_sse_done)(res);
                if (broken)
                    this.log.warn(`对话流式任务 ${task.id} 异常结束`);
            }
            return;
        }
        try {
            const final = await this.wait_for_task(task.id, timeout_ms);
            if (final.status !== 'done') {
                (0, httpUtils_1.send_error)(res, 502, final.status, final.error || '任务未完成');
                return;
            }
            const payload = (final.payload || {});
            const text = typeof payload.text === 'string' ? payload.text : '';
            (0, httpUtils_1.send_json)(res, 200, {
                id: `chatcmpl-${task.id}`,
                object: 'chat.completion',
                created,
                model: payload.model || model,
                choices: [{ index: 0, message: { role: 'assistant', content: text }, finish_reason: 'stop' }],
                usage: payload.usage || undefined,
            });
        }
        catch (error) {
            (0, httpUtils_1.send_error)(res, 504, 'upstream_timeout', error.message);
        }
    }
    /**
     * POST /v1/audio/speech：OpenAI 兼容 TTS，直接回音频字节。
     * 参数 req/res：HTTP 对象。body 形如 {input|text, voice, response_format}。
     */
    async handle_speech(req, res) {
        const body = await (0, httpUtils_1.read_json)(req, 1024 * 1024);
        const text = typeof body.input === 'string' ? body.input : (typeof body.text === 'string' ? body.text : '');
        if (!text.trim()) {
            (0, httpUtils_1.send_error)(res, 400, 'invalid_request', 'input 不能为空');
            return;
        }
        if (!this.has_capability('tts')) {
            (0, httpUtils_1.send_error)(res, 503, 'capability_offline', '当前没有在线的 tts 节点');
            return;
        }
        const format = typeof body.response_format === 'string' ? body.response_format : (typeof body.format === 'string' ? body.format : 'mp3');
        const { task } = this.hub.create_task({
            capability: 'tts',
            input: {
                text,
                voice: typeof body.voice === 'string' ? body.voice : undefined,
                format,
                speed: body.speed,
            },
            meta: { source: 'openai.speech' },
        }, [], Number.isFinite(body.timeoutMs) ? Number(body.timeoutMs) : undefined);
        try {
            const final = await this.wait_for_task(task.id, Number.isFinite(body.timeoutMs) ? Number(body.timeoutMs) : this.config.taskTimeoutSeconds * 1000);
            if (final.status !== 'done') {
                (0, httpUtils_1.send_error)(res, 502, final.status, final.error || '语音合成失败');
                return;
            }
            const part = this.hub.buffer.get(task.id, 0);
            if (!part || !part.buffer.length) {
                (0, httpUtils_1.send_error)(res, 502, 'empty_audio', '节点没有回传音频');
                return;
            }
            (0, httpUtils_1.send_bytes)(res, 200, part.mimeType || `audio/${format}`, part.buffer);
        }
        catch (error) {
            (0, httpUtils_1.send_error)(res, 504, 'upstream_timeout', error.message);
        }
    }
    /**
     * POST /v1/audio/transcriptions：OpenAI 兼容 ASR。
     * 参数 req/res：HTTP 对象。
     * 支持两种姿势：multipart/form-data（OpenAI SDK 默认）或直接把音频当 body。
     */
    async handle_transcription(req, res) {
        if (!this.has_capability('asr')) {
            (0, httpUtils_1.send_error)(res, 503, 'capability_offline', '当前没有在线的 asr 节点');
            return;
        }
        const content_type = String(req.headers['content-type'] || '');
        let audio;
        let mime_type = 'audio/mpeg';
        let language;
        let model;
        let prompt;
        if (content_type.toLowerCase().includes('multipart/form-data')) {
            if ((0, httpUtils_1.reject_if_too_large)(req, res, this.config.maxUploadBytes + 1024 * 1024, 'multipart 请求体'))
                return;
            const boundary = (0, multipart_1.read_boundary)(content_type);
            if (!boundary) {
                (0, httpUtils_1.send_error)(res, 400, 'invalid_request', 'multipart 缺少 boundary');
                return;
            }
            const body = await (0, httpUtils_1.read_body)(req, this.config.maxUploadBytes + 1024 * 1024);
            const parsed = (0, multipart_1.parse_multipart)(body, boundary);
            const file = parsed.files[0];
            if (!file) {
                (0, httpUtils_1.send_error)(res, 400, 'invalid_request', '没有收到音频文件（字段名任意）');
                return;
            }
            audio = file.data;
            mime_type = file.contentType || mime_type;
            language = parsed.fields.language || undefined;
            model = parsed.fields.model || undefined;
            prompt = parsed.fields.prompt || undefined;
        }
        else {
            if ((0, httpUtils_1.reject_if_too_large)(req, res, this.config.maxUploadBytes, '音频请求体'))
                return;
            audio = await (0, httpUtils_1.read_body)(req, this.config.maxUploadBytes);
            mime_type = content_type || mime_type;
            const { query } = (0, httpUtils_1.parse_url)(req);
            language = query.get('language') || undefined;
            model = query.get('model') || undefined;
            prompt = query.get('prompt') || undefined;
        }
        if (!audio.length) {
            (0, httpUtils_1.send_error)(res, 400, 'invalid_request', '音频为空');
            return;
        }
        const { task } = this.hub.create_task({
            capability: 'asr',
            input: { language, model, prompt, mimeType: mime_type, bytes: audio.length },
            meta: { source: 'openai.transcription' },
        }, [{ mimeType: mime_type, kind: 'audio', data: audio }]);
        try {
            const final = await this.wait_for_task(task.id, this.config.taskTimeoutSeconds * 1000);
            if (final.status !== 'done') {
                (0, httpUtils_1.send_error)(res, 502, final.status, final.error || '转写失败');
                return;
            }
            const payload = (final.payload || {});
            (0, httpUtils_1.send_json)(res, 200, {
                text: typeof payload.text === 'string' ? payload.text : '',
                language: payload.language || language || null,
                duration: payload.duration ?? null,
            });
        }
        catch (error) {
            (0, httpUtils_1.send_error)(res, 504, 'upstream_timeout', error.message);
        }
    }
    // ---------------------------------------------------------------- 同步等待
    /**
     * 等任务到终态（成功/失败/取消/过期），期间把增量事件回调出去。
     * 参数 task_id：任务 id；timeout_ms：最多等多久；on_event：进度回调（可选）。
     * 返回终态视图；超时 reject('wait_timeout')。
     */
    wait_for_task(task_id, timeout_ms, on_event) {
        return new Promise((resolve, reject) => {
            let settled = false;
            let timer = null;
            let unsubscribe = null;
            const finish = (fn) => {
                if (settled)
                    return;
                settled = true;
                if (timer)
                    clearTimeout(timer);
                if (unsubscribe)
                    unsubscribe();
                fn();
            };
            const check_final = () => {
                const view = this.hub.get_task(task_id);
                if (!view) {
                    finish(() => reject(new Error('task_not_found')));
                    return true;
                }
                if (view.status === 'done' || view.status === 'failed' || view.status === 'cancelled' || view.status === 'expired') {
                    finish(() => resolve(view));
                    return true;
                }
                return false;
            };
            unsubscribe = this.hub.subscribe_progress(task_id, (event) => {
                if (on_event)
                    on_event(event);
                const kind = event.type;
                if (kind === 'task.done' || kind === 'task.failed' || kind === 'task.cancelled' || kind === 'task.expired') {
                    const view = this.hub.get_task(task_id);
                    finish(() => resolve(view));
                }
            });
            if (check_final())
                return;
            timer = setTimeout(() => {
                finish(() => reject(new Error('wait_timeout')));
            }, Math.max(1000, timeout_ms));
            if (typeof timer.unref === 'function')
                timer.unref();
        });
    }
    /**
     * 是否有该能力的节点（不要求有空闲槽位）。
     * 参数 name：能力名。
     */
    has_capability(name) {
        return this.hub.nodes.capabilities_online().some((item) => item.name === name);
    }
}
exports.hubServer = hubServer;

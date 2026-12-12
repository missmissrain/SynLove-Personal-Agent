/** 功能：VPS Hub启动入口。实现：仅供 TerminalRelay Hub 内部调用；注册参数沿用本模块配置，缺省值由 Hub 配置统一提供。 */
"use strict";
/**
 * Hub 启动器：读配置、起服务、处理退出信号。
 *
 * 负责的功能：
 * - 解析命令行（`--config`、`--port`、`--token`、`--level`）；
 * - 读 config/hub.json（可用环境变量 RELAY_TOKEN / RELAY_PORT 覆盖）；
 * - 起 hubServer，打印实际监听地址与令牌提示；
 * - 收到 Ctrl+C / SIGTERM 时优雅关闭（先停定时器与连接，再关 http），5 秒后强退兜底。
 *
 * 注册参数（命令行）：
 *   --config  配置文件路径，默认 config/hub.json
 *   --port    覆盖端口（VPS 上用 Caddy 反代时通常还是监听 127.0.0.1 的 9010）
 *   --token   覆盖令牌（临时调试用；长期部署请用 RELAY_TOKEN 环境变量）
 *   --level   日志级别 debug/info/warn/error
 */
var __importDefault = (this && this.__importDefault) || function (mod) {
    return (mod && mod.__esModule) ? mod : { "default": mod };
};
Object.defineProperty(exports, "__esModule", { value: true });
const node_path_1 = __importDefault(require("node:path"));
const configLoader_1 = require("../common/configLoader");
const logger_1 = require("../common/logger");
const hubServer_1 = require("../hub/hubServer");
async function main(argv) {
    const args = parse_args(argv);
    const config_path = args.config
        ? node_path_1.default.resolve((0, configLoader_1.project_root)(), String(args.config))
        : undefined;
    const config = (0, configLoader_1.load_hub_config)(config_path ?? undefined);
    if (args.port)
        config.port = Number(args.port);
    if (args.token)
        config.token = String(args.token);
    if (args.level)
        config.logLevel = String(args.level);
    const log = new logger_1.logger('hub', { level: config.logLevel, file: config.logFile });
    const server = new hubServer_1.hubServer(config, log);
    try {
        const address = await server.start();
        const scheme = server.scheme();
        log.info(`Hub 已就绪：${scheme}://${address.host}:${address.port}（节点用 ${scheme === 'https' ? 'wss' : 'ws'}://<host>:${address.port}/ws/node）`);
    }
    catch (error) {
        log.error(`Hub 启动失败：${error.message}`);
        process.exit(1);
    }
    let closing = false;
    const shutdown = async (signal) => {
        if (closing)
            return;
        closing = true;
        log.info(`收到 ${signal}，开始关闭`);
        const force = setTimeout(() => {
            log.warn('关闭超时，强制退出');
            process.exit(0);
        }, 5000);
        force.unref();
        try {
            await server.stop();
        }
        catch (error) {
            log.warn(`关闭时异常：${error.message}`);
        }
        await log.close();
        clearTimeout(force);
        process.exit(0);
    };
    process.on('SIGINT', () => void shutdown('SIGINT'));
    process.on('SIGTERM', () => void shutdown('SIGTERM'));
    process.on('uncaughtException', (error) => {
        log.error(`未捕获异常：${error.message}`);
    });
    process.on('unhandledRejection', (reason) => {
        log.error(`未处理的 Promise 拒绝：${String(reason)}`);
    });
}
/** 解析 `--key value` 形式的参数。参数 argv：process.argv。 */
function parse_args(argv) {
    const out = {};
    for (let index = 2; index < argv.length; index += 1) {
        const token = argv[index];
        if (!token.startsWith('--'))
            continue;
        const key = token.slice(2);
        const next = argv[index + 1];
        if (next && !next.startsWith('--')) {
            out[key] = next;
            index += 1;
        }
        else {
            out[key] = true;
        }
    }
    return out;
}
void main(process.argv).catch((error) => {
    process.stderr.write(`Hub 启动失败：${error.message}\n`);
    process.exit(1);
});

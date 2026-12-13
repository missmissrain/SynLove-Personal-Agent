import type { Context } from '@deepseek-ai/cordis';
export declare class CoreConversationRuntime {
    private readonly ctx;
    private readonly root;
    private readonly host;
    private bridge;
    private readonly disposers;
    private readonly bound;
    private profile;
    private channels;
    /** ctx/root为Core上下文及部署根；构造不读取通道凭据或启动平台连接。 */
    constructor(ctx: Context, root: string);
    /** 无参数；按需共享服务适配器，不创建本地记忆库或第二套存储。 */
    private memory_suite;
    /** child为Agent工具上下文，worker表示执行角色；各入口复用幂等注册器。 */
    private mount_tools;
    /** agent为Core共享会话；只安装通用工具与画像，不绑定任一平台的出站回调。 */
    private bind_agent;
    /** 无参数；共享会话ID由Core持有，用户未启用通道时仍可由语音/文本桥访问。 */
    private resolve_agent;
    /** 无参数；接管全局观测及已登记语音桥，不以微信/QQ配置决定Core能力。 */
    start_runtime(): Promise<void>;
    /** 无参数；只关闭Core通用入口和观测，会话释放统一由根作用域的唯一Host负责。 */
    close_runtime(): Promise<void>;
}

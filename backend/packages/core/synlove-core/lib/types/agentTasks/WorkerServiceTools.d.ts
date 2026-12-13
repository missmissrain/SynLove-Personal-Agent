export declare class WorkerServiceTools {
    private root;
    /** root为所属个人实例目录；不使用模型或任务文本指定连接端点。 */
    constructor(root: string);
    /** 无参数；插件统一通过公共 MCP 桥装配，桌面配置由 windows 插件持有。 */
    plugin_specs(): Array<[string, string, string[], number]>;
    /** 无参数；只传递终端私有配置路径，解析和验证由终端 MCP 自己执行。 */
    service_specs(): Array<[string, string, string[], number]>;
    /** child为独立执行上下文；返回本轮成功挂载的MCP数量，服务离线仍如实说明。 */
    mount_tools(child: any): Promise<number>;
}

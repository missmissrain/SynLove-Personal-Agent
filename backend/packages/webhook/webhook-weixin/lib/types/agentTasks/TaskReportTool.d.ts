export declare class TaskReportTool {
    private root;
    private id;
    /** root、id 均由任务工厂绑定，不能由模型修改。 */
    constructor(root: string, id: string);
    /** ctx 为执行者作用域；注册仅写入当前任务固定产物的工具。 */
    mount_tool(ctx: any): void;
}

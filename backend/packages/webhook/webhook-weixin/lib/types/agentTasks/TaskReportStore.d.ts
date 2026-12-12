export declare class TaskReportStore {
    private root;
    /** root 为宿主固定目录，不采用任务正文中可能过时的目录。 */
    constructor(root: string);
    /** id 为任务标识、kind 为产物类型；校验路径固定在本实例目录内。 */
    get_path(id: string, kind?: 'report' | 'summary'): string;
    /** id 为任务标识，text 为完整正文，kind 默认为报告；原子写入，返回真实文件路径。 */
    save_report(id: string, text: string, kind?: 'report' | 'summary'): any;
    /** task 为宿主保存的任务；完整总结独立归档，不覆盖执行者已保存的长报告。 */
    persist_result(task: any): any;
    /** id 为任务标识；只返回报告是否存在与字符数，不读正文，用于任务结果附带产物信息。 */
    report_info(id: string): any;
    /** id 为任务标识，offset/limit 为字符窗口；只读文本片段，缺失或越界时返回空串。 */
    read_report(id: string, offset?: number, limit?: number): any;
}

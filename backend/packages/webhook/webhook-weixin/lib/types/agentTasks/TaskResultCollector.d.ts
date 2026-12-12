export declare class TaskResultCollector {
    /** agent 为执行/主人格 Agent，boundary 为本次执行起点；cancelled 表示真实取消请求。 */
    collect_result(agent: any, boundary?: number, cancelled?: boolean, execution?: boolean, progress?: any[]): any;
}

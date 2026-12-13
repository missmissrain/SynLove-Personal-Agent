export declare class TaskEvidence {
    private root;
    /** root为本任务固定工作区，不能由执行者临时改写。 */
    constructor(root: string);
    /** agent为执行会话，id为宿主任务ID；保存有界证据并返回结构，不读取文件正文。 */
    collect_evidence(agent: any, id: string): any;
}

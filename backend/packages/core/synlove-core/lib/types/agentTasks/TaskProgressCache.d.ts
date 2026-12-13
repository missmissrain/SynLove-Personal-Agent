export declare class TaskProgressCache {
    private root;
    /** root 为宿主工作目录；只用来拼固定子目录，不读取其他位置。 */
    constructor(root: string);
    /** 无参数；缓存目录按工程固定放在 runtime/agentTasks/progress。 */
    private dir;
    /** id 为任务ID，只允许安全字符，避免拼出目录外的路径。 */
    private path;
    /** id 为任务ID，text 为本轮助手回复正文，at 为时间戳；追加一行，每一条都保留。 */
    append(id: string, text: string, at: number): void;
    /** id 为任务ID；返回缓存条目数，用于主人格判断有没有新回复。 */
    count(id: string): number;
    /** id 为任务ID，limit 最多返回多少条（默认30，最新的在后）；返回缓存条目，没有缓存时为空数组。 */
    read(id: string, limit?: number): any[];
    /** id 为任务ID；任务结束（成功、失败、取消、超时）后整份删除。 */
    clear(id: string): void;
}

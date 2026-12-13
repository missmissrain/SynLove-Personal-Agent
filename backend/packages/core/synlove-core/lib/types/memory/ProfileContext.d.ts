/** 画像只读接口。 */
export interface ProfileGraphLike {
    find(name: string): Promise<{
        readonly notes?: string;
    } | undefined>;
}
/**
 * 把备注整理成注入文本。
 *
 * @param notes - 主人节点备注。
 * @param now - 生成时间。
 */
export declare function build_profile_text(notes: string, now?: number): string;
/** 画像摘要缓存。 */
export declare class ProfileContext {
    private readonly graph;
    private text;
    private hash;
    constructor(graph: ProfileGraphLike);
    /** 当前缓存的摘要；还没刷新时是空串。 */
    current(): string;
    /** 重新读图谱并刷新摘要；备注没变就不重写。 */
    refresh(): Promise<string>;
}

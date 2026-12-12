/** 共享进程内的观测副本写入器，不拥有业务会话或消息生命周期。 */
export class ObservationRecorder {
    static roots: Map<any, any>;
    static turns: Map<any, any>;
    static outbound: Map<any, any>;
    static queue: any[];
    static pending: any;
    static remote_queue: any[];
    static remote_pending: any;
    static config: {
        maxFileBytes: number;
        retainedFiles: number;
        maxQueuedEvents: number;
    };
    static configuredPath: string;
    static dropped: number;
    /**
     * 返回完整 SHA-256，不保存正文。
     * @param value - 需取指纹的数据。
     * @returns 内容指纹。
     */
    static fingerprint(value: any): string;
    /**
     * 返回当前轮次副本，供探针关联，不参与业务决策。
     * @param session_id - 会话 ID。
     * @returns 当前关联；未观察到轮次时为 undefined。
     */
    static current(session_id: any): any;
    /**
     * 只返回本进程实际观察到的关联，不猜测重启前的数据。
     * @param session_id - 会话 ID。
     * @param turn - 已提交的轮次编号。
     * @returns 已观察到的关联副本，或 undefined。
     */
    static turn_context(session_id: any, turn: any): any;
    /**
     * 固定已创建发送记录的关联，避免后续轮次覆盖。
     * @param id - 发送记录 ID。
     * @param session_id - 所属会话。
     * @param turn - 发送记录所属轮次。
     */
    static bind_outbound(id: any, session_id: any, turn: any): void;
    /**
     * 恢复发送不伪造 trace。
     * @param id - 发送记录 ID。
     * @returns 原入队关联的副本；未知关联为 undefined。
     */
    static outbound_context(id: any): any;
    /**
     * 删除已释放会话的非权威关联，不改变执行状态。
     * @param session_id - 已释放会话。
     */
    static forget_session(session_id: any): void;
    /**
     * 只提取轮次、工具名和结果状态。
     * @param session_id - 事件所属会话。
     * @param event - 已提交会话事件的只读投影。
     */
    static observe_event(session_id: any, event: any): void;
    /**
     * 关闭观测时模型适配器不添加追踪头。
     * @returns 是否配置本地观测输出。
     */
    static enabled(): boolean;
    /**
     * 参数 options：实际模型输入；source：接收观测标识的原始流工厂。
     * 原样转发流，独立记录请求、用量、首字延迟和终态；取消与错误不会算作成功。
     * @param options - 实际模型请求。
     * @param source - 接收观测标识的原始流工厂。
     * @returns 原样转发的异步模型流。
     */
    static model_stream(options: any, source: any): AsyncGenerator<any, void, unknown>;
    /**
     * 异步有界写入，满队列丢弃观测，不阻塞业务。
     * @param record - 仅提取允许字段的观测元数据。
     */
    static emit(record: any): void;
    /** 参数 options：实际请求；只在独立人格原文确实进入系统消息时记录其稳定版本。 */
    static persona_version(options: any): string;
    /**
     * 等待当前诊断队列排空，供测试和受控关闭使用。
     * @returns 排空完成的 Promise；写入失败计入丢弃数。
     */
    static flush(): Promise<void>;
    /** 无参数；单写者收尾时检查新入队事件，避免微任务切换时遗留最后一条。 */
    static start_writer(): void;
    /** 读取观测远程端点；未配置时保持本地 JSONL 行为。 */
    static remote_url(): {
        url: string;
        apiKey: string;
    };
    /** 启动单写者远程队列，不阻塞模型调用。 */
    static start_remote_writer(): void;
    /** 顺序提交远程观测；网络失败只累计丢弃，不影响模型主流程。 */
    static drain_remote(): Promise<void>;
    /** 无参数；解析本地观测路径和轮转上限。 */
    static log_path(): string;
    /** 无参数；单写者按顺序落盘与轮转，任何 I/O 故障仅累计丢弃数。 */
    static drain(): Promise<void>;
}

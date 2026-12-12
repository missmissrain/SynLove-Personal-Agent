import { TaskResultCollector } from './TaskResultCollector.ts';
import { TaskNoticeTracker } from './TaskNoticeTracker.ts';
import { TaskDeadlineMonitor } from './TaskDeadlineMonitor.ts';
/** 注册实际下发的任务结果来源；form/summary沿用现有消息协议，不扩大通用来源类型。 */
declare module '@deepseek-ai/dsh-llm' {
    interface MessageSourceMap {
        'synlove-task-result': {
            readonly kind: 'synlove-task-result';
            readonly form: 'notice';
            readonly summary: string;
        };
    }
}
export declare class PresenterEventBridge {
    private runtime;
    busy: Set<string>;
    active: Map<string, any>;
    collector: TaskResultCollector;
    pumping?: Promise<void>;
    stopped: boolean;
    retries: Map<string, {
        count: number;
        at: number;
    }>;
    rendering: Set<any>;
    /** runtime 为本机调度器，不接受任意模型提供的回调。 */
    constructor(runtime: any);
    delivery: TaskNoticeTracker;
    deadlines: TaskDeadlineMonitor;
    /** session 为主会话；连接器用此状态避免把自动结果轮次发给最近另一平台。 */
    is_presenting(session: string): boolean;
    /** 无参数；只领取已保存的终态，目标通道尚未注册时保持待办。 */
    pump_results(): Promise<void>;
    /** 无参数；单通道串行领取，避免并发定时器重复处理同一终态。 */
    deliver_results(): Promise<void>;
    /** 无参数；结束前等待在途通知，数据库由调度器最后关闭。 */
    close_bridge(): Promise<void>;
    /** agent 为主人格，task 为不可变结果；使用空历史的同人格会话，失败草稿不进入主聊天。 */
    present_result(agent: any, task: any): Promise<string>;
    /** agent 为专用表达会话，task 为持久结果；只有正常结束的完整正文才可入队。 */
    render_result(agent: any, task: any): Promise<string>;
    /** name为固定通知提示词文件名；部署漏文件时沿用已安装的主人格协议，不中断回报链路。 */
    load_notice_prompt(name: string): string;
}

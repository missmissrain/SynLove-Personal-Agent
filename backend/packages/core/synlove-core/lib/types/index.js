import { CoreConversationRuntime } from './CoreConversationRuntime.js';
export const name = 'synlove-core-conversation';
export const inject = [
    'agents',
    'agentPresets',
    'sessionPersistence',
    'llm'
];
export function apply(ctx, config) {
    const runtime = new CoreConversationRuntime(ctx, config.root);
    ctx.effect(async ()=>{
        try {
            await runtime.start_runtime();
        } catch (error) {
            await runtime.close_runtime();
            throw error;
        }
        return ()=>runtime.close_runtime();
    });
}
export * from './session/HarnessSessionHost.js';
export * from './agentTasks/TaskRuntime.js';

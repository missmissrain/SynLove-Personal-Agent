import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { ObservationRecorder } from '@deepseek-ai/dsh-llm';
import { HarnessSessionHost } from './session/HarnessSessionHost.js';
import { MemoryRemoteClient } from './memory/memoryRemoteClient.js';
import { get_shared_memory, set_shared_memory } from './memory/sharedMemory.js';
import { ProfileContext } from './memory/ProfileContext.js';
import { register_timeline_tools } from './memory/timelineTools.js';
import { register_graph_tools } from './memory/graphTools.js';
import { register_notebook_tools } from './notebook/NotebookTools.js';
import { register_notify_tools } from './notifications/NotifyTools.js';
import { register_bridge_result_tools } from './coding/BridgeResultTools.js';
import { register_bridge_session_tools } from './coding/BridgeSessionTools.js';
import { create_notify_settings } from './notifications/NotifySettings.js';
import { StateRemoteClient } from './state/StateRemoteClient.js';
import { VoiceTurnBridge } from './VoiceTurnBridge.js';
import { CoreChannelRuntime } from './CoreChannelRuntime.js';
export class CoreConversationRuntime {
    ctx;
    root;
    host;
    bridge;
    disposers = [];
    bound = new WeakSet();
    voice_tools = new WeakSet();
    profile;
    channels;
    constructor(ctx, root){
        if (!root || !process.env.DSH_DEFAULT_PROVIDER || !process.env.DSH_DEFAULT_MODEL) throw new Error('Core通用运行时缺少根目录或Models元数据');
        this.ctx = ctx;
        this.root = root;
        this.host = HarnessSessionHost.for_context(ctx, {
            workspace_path: root,
            provider: process.env.DSH_DEFAULT_PROVIDER,
            model: process.env.DSH_DEFAULT_MODEL,
            agent_preset: 'weixin-lite'
        });
    }
    memory_suite() {
        let suite = get_shared_memory();
        if (!suite) {
            const memory = new MemoryRemoteClient();
            suite = {
                timeline: memory,
                graph: memory
            };
            set_shared_memory(suite);
        }
        return suite;
    }
    mount_tools(child, worker = false) {
        const suite = this.memory_suite();
        if (process.env.DSH_TIMELINE_ENABLED !== '0') register_timeline_tools(child, suite.timeline);
        register_graph_tools(child, suite.graph);
        register_notebook_tools(child);
        if (worker || !this.host.tasks) {
            const state = new StateRemoteClient();
            register_notify_tools(child, create_notify_settings(state));
            register_bridge_result_tools(child, state);
            register_bridge_session_tools(child);
        }
    }
    bind_agent(agent) {
        if (this.bound.has(agent)) return;
        this.mount_tools(agent.ctx);
        if (!this.profile) this.profile = new ProfileContext(this.memory_suite().graph);
        const profile = this.profile;
        agent.ctx.systemPrompt.section({
            name: 'synlove:profile-digest',
            order: 99990,
            text: ()=>profile.current() || '【主人画像】正在读取。'
        });
        if (!profile.current()) void profile.refresh().catch((error)=>{
            console.error(`[CoreProfile] refresh=failed errorType=${error instanceof Error ? error.name : 'Error'}`);
        });
        if (this.host.tasks) agent.tasks = this.host.tasks;
        this.bound.add(agent);
    }
    async resolve_agent() {
        const home = process.env.DSH_HOME;
        if (!home) throw new Error('Core未登记会话目录');
        const path = join(home, 'shared-session.txt');
        const id = existsSync(path) ? readFileSync(path, 'utf8').split('\n')[0].trim() : 'main';
        const agent = this.host.get_agent(id) ?? await this.host.resume_agent(id);
        this.bind_agent(agent);
        this.ensure_voice_tools(agent);
        return agent;
    }
    /** 为语音会话挂载提醒 MCP，并补充提醒协议，避免模型在无工具时虚构成功。 */
    async ensure_voice_tools(agent) {
        if (this.voice_tools.has(agent)) return;
        const protocol = join(this.root, 'prompts/PresenterProtocol.md');
        if (existsSync(protocol)) agent.ctx.systemPrompt.section({
            name: 'synlove:voice-reminder-protocol',
            order: 100001,
            text: readFileSync(protocol, 'utf8')
        });
        this.voice_tools.add(agent);
    }
    async start_runtime() {
        this.host.assert_capabilities();
        this.memory_suite();
        const setup = (agent)=>this.bind_agent(agent);
        this.host.agent_setup = setup;
        this.disposers.push(()=>{
            if (this.host.agent_setup === setup) this.host.agent_setup = undefined;
        });
        this.disposers.push(this.ctx.on('session/event', (session, event)=>{
            try {
                ObservationRecorder.observe_event(String(session.id), event);
            } catch  {}
            if (String(event.type) === 'compaction/end' && this.profile) void this.profile.refresh().catch((error)=>{
                console.error(`[CoreProfile] refresh=failed errorType=${error instanceof Error ? error.name : 'Error'}`);
            });
        }), this.ctx.on('session/disposed', (session)=>ObservationRecorder.forget_session(String(session.id))));
        if (this.host.tasks) {
            const tasks = this.host.tasks;
            const setup_worker = (child)=>this.mount_tools(child, true);
            tasks.worker_setup = setup_worker;
            this.disposers.push(()=>{
                if (tasks.worker_setup === setup_worker) tasks.worker_setup = undefined;
            });
        }
        if (!process.env.SYNLOVE_PRIMARY_AGENT_PORT) throw new Error('Core语音入口未登记');
        const path = join(this.root, 'prompts/VoiceInteraction.md');
        const prompt = existsSync(path) ? readFileSync(path, 'utf8') : '';
        this.bridge = new VoiceTurnBridge(async ()=>{
            if (!prompt.trim()) throw new Error('Core语音提示词未配置');
            return this.resolve_agent();
        }, prompt);
        await this.bridge.start_bridge();
        this.channels = new CoreChannelRuntime(this.ctx, this.root);
        this.channels.start_runtime();
    }
    async close_runtime() {
        this.bridge?.stop_bridge();
        await this.channels?.close_runtime();
        for (const dispose of this.disposers.splice(0))dispose();
    }
}

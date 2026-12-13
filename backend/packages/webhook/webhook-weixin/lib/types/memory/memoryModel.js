import { probe } from '../../../../../core/synlove-core/lib/types/diagnostics/Probe.js';
import { ServiceRpcClient } from '../../../../../../../kernel/transport/ServiceRpcClient.js';
import { service_config } from '../../../../../../../kernel/registry/ServiceCatalog.js';
const DEFAULT_CLOUD_MODEL = 'volcengine/doubao-seed-2-0-pro-260215';
function model_candidate(value) {
    const cut = value.indexOf('/');
    if (cut <= 0 || cut === value.length - 1) throw new Error('记忆模型必须指定 provider/model');
    return {
        provider: value.slice(0, cut),
        model: value.slice(cut + 1)
    };
}
export function create_memory_model(options) {
    const timeout_ms = options?.timeout_ms ?? Number(process.env.SYNLOVE_LLM_TIMEOUT_MS ?? '300000');
    const fetch_impl = options?.fetch_impl ?? fetch;
    const engine = options.engine;
    const models = new ServiceRpcClient({
        ...service_config('modelhub', options.modelhub_url === undefined ? {} : {
            base_url: options.modelhub_url
        }),
        timeout_ms,
        fetch_impl
    }, 'modelhub');
    let model;
    let label;
    if (engine === 'cloud') {
        const wanted = options.cloud_model?.trim() || DEFAULT_CLOUD_MODEL;
        model_candidate(wanted);
        model = wanted;
        label = `云端 ${wanted}`;
    } else {
        model = `gemma-local/${options.gemma_model ?? process.env.DSH_GEMMA_MODEL ?? 'gemma-4-E4B-it-Q4_K_M'}`;
        label = `本地 Gemma（${model}）`;
    }
    const make_model = (candidate)=>async (content, max_tokens)=>{
            const { provider, model: selected } = model_candidate(candidate);
            const blocks = Array.isArray(content) ? content : [
                {
                    type: 'text',
                    text: String(content)
                }
            ];
            const instruction = blocks.find((item)=>item.type === 'text')?.text ?? '';
            const image = blocks.find((item)=>item.type === 'image_url')?.image_url?.url;
            const match = typeof image === 'string' ? /^data:(image\/(?:jpeg|png|webp));base64,(.+)$/.exec(image) : null;
            const encoded = match?.[2];
            if (image !== undefined && !encoded) throw new Error('记忆图片编码无效');
            const result = await models.post_json('/v1/config/infer', {
                provider,
                model: selected,
                prompt: '',
                text: instruction,
                maxTokens: max_tokens,
                ...encoded ? {
                    imageBase64: encoded,
                    imageMime: match[1]
                } : {}
            });
            if (result.ok !== true || !result.text?.trim()) throw new Error(`Models 未返回有效正文（${candidate}）`);
            return result.text;
        };
    const chat = make_model(model);
    const fallback_wanted = engine === 'cloud' ? options.cloud_fallback?.trim() || process.env.DSH_MEMORY_CLOUD_FALLBACK?.trim() || '' : '';
    const fallback_chat = fallback_wanted === '' ? undefined : make_model(fallback_wanted);
    const complete = async (content, max_tokens)=>{
        try {
            return await chat(content, max_tokens);
        } catch (error) {
            if (fallback_chat === undefined) throw error;
            probe('memory-model', 'fallback', {
                from: label,
                error: String(error).slice(0, 200)
            });
            return await fallback_chat(content, max_tokens);
        }
    };
    return {
        label,
        complete: (prompt, max_tokens)=>complete(prompt, max_tokens ?? 2000),
        describe_image: async (input)=>{
            const instruction = '用一句中文描述这张图片的主要内容（谁/什么、在哪、在做什么、明显的文字）。' + '只输出这一句话，不要评价、不要客套。';
            return complete([
                {
                    type: 'text',
                    text: instruction
                },
                {
                    type: 'image_url',
                    image_url: {
                        url: `data:${input.media_type};base64,${Buffer.from(input.data).toString('base64')}`
                    }
                }
            ], 200);
        }
    };
}

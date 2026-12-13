import { createHash } from 'node:crypto';
export function build_profile_text(notes, now = Date.now()) {
    const body = notes.trim();
    if (body === '') return '【主人画像（知识图谱）】\n暂时没有画像。';
    const date = new Date(now);
    const stamp = `${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}` + ` ${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
    return `【主人画像（知识图谱，更新于 ${stamp}）】\n${body.slice(0, 1400)}`;
}
export class ProfileContext {
    graph;
    text = '';
    hash = '';
    constructor(graph){
        this.graph = graph;
    }
    current() {
        return this.text;
    }
    async refresh() {
        try {
            const node = await this.graph.find('主人');
            const notes = (node?.notes ?? '').trim();
            const next = createHash('sha256').update(notes).digest('hex');
            if (next === this.hash && this.text !== '') return this.text;
            this.hash = next;
            this.text = build_profile_text(notes);
            return this.text;
        } catch (error) {
            console.error(`[CoreProfile] refresh=unavailable errorType=${error instanceof Error ? error.name : 'Error'}`);
            return this.text;
        }
    }
}

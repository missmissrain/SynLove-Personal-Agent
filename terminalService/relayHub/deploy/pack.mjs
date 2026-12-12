/**
 * 打部署包：把终端与中继服务的 Hub 源码、依赖和配置模板压成 tar.gz。
 *
 * 负责的功能：
 * - 先校验现存 Hub JS 源码；历史 TypeScript 已不可恢复；
 * - 把 Hub dist/、node_modules/、package.json、config/ 拷进暂存目录；
 * - 用系统自带 tar 压成 out/synlove-relay.tar.gz（Linux 上解压即用，服务器不需要 npm）；
 * - 之所以把 node_modules 一起打包：本项目运行时依赖只有 ws，纯 JS，跨平台可直接用，
 *   而服务器在境外访问 npm/Docker Hub 都慢或不通，本地装好传过去最省事。
 *
 * 注册参数（命令行）：
 *   无参数。可在项目根目录直接 `node deploy/pack.mjs`。
 */

import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const stage = path.join(root, 'out', 'deploy-package');
const archive = path.join(root, 'out', 'synlove-relay.tar.gz');

// 1) 校验可维护的 JavaScript 源码
console.log('校验 Relay JavaScript ...');
execFileSync(process.execPath, [path.join(root, 'deploy', 'CheckRuntime.mjs')],
  { cwd: root, stdio: 'inherit' });

// 2) 清空暂存目录
fs.rmSync(stage, { recursive: true, force: true });
fs.mkdirSync(stage, { recursive: true });

// 3) 拷贝需要上服务器的内容
//    只带运行时真正需要的 ws（devDependencies 里的 typescript/tsx/esbuild 有 9MB 多，服务器上用不到）
const items = ['dist', 'package.json', 'package-lock.json', 'config', 'docs', 'deploy'];
for (const item of items) {
  const from = path.join(root, item);
  if (!fs.existsSync(from)) {
    console.warn(`跳过不存在的 ${item}`);
    continue;
  }
  copy_tree(from, path.join(stage, item));
}
const ws = path.join(root, 'node_modules', 'ws');
if (!fs.existsSync(ws)) throw new Error('缺少 Hub 的 ws 依赖，请先安装本模块依赖');
copy_tree(ws, path.join(stage, 'node_modules', 'ws'));

/**
 * 递归拷贝（不用 fs.cpSync：本机 Node 24 上 cpSync 递归会直接把进程干掉，退出码 9）。
 * 参数 from：源文件或目录；to：目标文件或目录。目录会自动建。
 */
function copy_tree(from, to) {
  const stat = fs.statSync(from);
  if (stat.isDirectory()) {
    fs.mkdirSync(to, { recursive: true });
    for (const name of fs.readdirSync(from)) {
      if (name.endsWith('.js.map')) continue;
      copy_tree(path.join(from, name), path.join(to, name));
    }
    return;
  }
  fs.copyFileSync(from, to);
}

// 4) 打 tar（Windows 自带的 bsdtar 与 Linux tar 都认 gzip）
fs.rmSync(archive, { force: true });
execFileSync('tar', ['-czf', archive, '-C', stage, '.'], { stdio: 'inherit' });

const size = fs.statSync(archive).size;
console.log(`打包完成：${archive}（${(size / 1024 / 1024).toFixed(2)} MB）`);

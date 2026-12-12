/** 功能：验证锁定的真实SILK可选依赖与微信转码发布契约，不采集或播放用户音频。
 * 注册参数：无；用本地生成PCM和真实WASM编解码器验证，失败保留原始SILK。
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { transcode_silk_to_wav } from '../backend/packages/webhook/webhook-weixin/lib/types/media/mediaTranscoder.js'

const require = createRequire(new URL('../backend/package.json', import.meta.url))
const { encode } = require('silk-wasm')

class WeixinMediaCodecFixture {
  /** rate为采样率；生成200毫秒单声道16位PCM，全部测试数据为合成波形。 */
  create_pcm(rate) {
    const samples = Math.floor(rate / 5)
    const data = Buffer.alloc(samples * 2)
    for (let i = 0; i < samples; i++) data.writeInt16LE(Math.round(Math.sin(i * 2 * Math.PI * 440 / rate) * 8000), i * 2)
    return data
  }
}

test('真实SILK依赖可将合成PCM编码后经微信发布模块转换为合法WAV', async () => {
  const rate = 24000
  const pcm = new WeixinMediaCodecFixture().create_pcm(rate)
  const encoded = await encode(pcm, rate)
  const result = await transcode_silk_to_wav(encoded.data, rate)
  assert.equal(result.transcoded, true)
  assert.equal(result.mime_type, 'audio/wav')
  const wav = Buffer.from(result.data)
  assert.equal(wav.subarray(0, 4).toString(), 'RIFF')
  assert.equal(wav.subarray(8, 12).toString(), 'WAVE')
  assert.equal(wav.readUInt32LE(24), rate)
  assert.equal(wav.readUInt16LE(22), 1)
  assert.equal(wav.readUInt16LE(34), 16)
  assert.equal(wav.readUInt32LE(4) + 8, wav.length)
  assert.equal(wav.readUInt32LE(40) + 44, wav.length)
  assert.ok(wav.length > 44)
})

test('无效SILK保持原始字节和明确未转码标记', async () => {
  const original = new Uint8Array([1, 2, 3, 4])
  const result = await transcode_silk_to_wav(original)
  assert.equal(result.transcoded, false)
  assert.equal(result.mime_type, 'audio/silk')
  assert.deepEqual(result.data, original)
})

/**
 * SynLove · Electron 桌面壳。
 *
 * 行为约定（按用户要求）：
 * - **右上角的叉叉 = 最小化到任务栏**（托盘），不退出程序；
 * - **右击托盘图标 → 菜单里有"退出"**，那才是真正关闭；
 * - 左击托盘图标 → 重新显示窗口。
 *
 * 控制台 HTTP 服务由统一服务启动器持有，桌面壳只连接其健康接口。
 */

const electron = require('electron')
const { app, Menu, Tray, nativeImage, shell, dialog } = electron
const { ConsoleStartup } = require('./ConsoleStartup.js')
const { appendFileSync, writeFileSync } = require('node:fs')
const { join } = require('node:path')
const { DesktopIdentity } = require('./DesktopIdentity.js')
const { DesktopWindow } = require('./DesktopWindow.js')
const { SystemShutdown } = require('./SystemShutdown.js')
const { NodeHttpClient } = require('../kernel/transport/NodeHttpClient.cjs')

/** 把启动与异常写进 console/electron.log，方便事后排查（GUI 的报错在终端里看不到）。 */
const LOG = join(__dirname, 'electron.log')
function log(...parts) {
  try {
    appendFileSync(LOG, `[${new Date().toISOString()}] ${parts.join(' ')}\n`, 'utf8')
  } catch { /* 日志写不进去也不该影响启动 */ }
}
process.on('uncaughtException', error => log('uncaughtException:', error?.stack ?? String(error)))
process.on('unhandledRejection', reason => log('unhandledRejection:', String(reason)))

const PORT = Number(process.env.CONSOLE_PORT ?? 3082)
const URL = `http://127.0.0.1:${PORT}`
const startup = new ConsoleStartup({ url: URL, log })
const HERE = __dirname
const identity = new DesktopIdentity({ app, shell, root: HERE, log })
const shutdown = new SystemShutdown(URL, log)
/**
 * 开机自启用 `--hidden` 启动：只驻留托盘，不弹窗口。
 * 手动双击 start-console-gui.cmd 时不带这个参数，会正常显示窗口。
 */
const START_HIDDEN = process.argv.includes('--hidden')

/** 应用是否正在退出（用它区分"叉叉"与"真退出"）。 */
let quitting = false
let mainWindow = null
let tray = null

// 用户提供的原创图标同时用于窗口和托盘；运行时只读取导出的轻量 PNG。
const icon = nativeImage.createFromPath(join(HERE, 'public', 'assets', 'BrandIcon.png'))
if (icon.isEmpty()) log('品牌图标加载失败：public/assets/BrandIcon.png')
const desktop = new DesktopWindow({ electron, url: URL, preload: join(HERE, 'DesktopPreload.js'), icon, log })

// ── 控制台 HTTP 服务 ──────────────────────────────────────────────────────

/** 无参数；只核查独立控制台服务的健康身份，不在 GUI 中启动进程。 */
async function ensure_server() {
  return await console_api_alive()
    ? { ok: true, detail: '独立控制台服务已就绪' }
    : { ok: false, detail: '独立控制台服务未就绪；请检查服务启动器和 Facts 状态' }
}

// ── 窗口 ───────────────────────────────────────────────────────────────────

function create_window() {
  mainWindow = desktop.create_window()
  // 记录窗口生命周期和渲染器退出原因，区分真正崩溃与被收起到托盘。
  mainWindow.on('show', () => log('window shown'))
  mainWindow.on('restore', () => log('window restored'))
  mainWindow.on('minimize', () => log('window minimized'))
  mainWindow.on('close', () => log('window close requested | quitting=', quitting))
  mainWindow.on('closed', () => log('window closed'))
  mainWindow.webContents.on('did-finish-load', () => log('renderer did-finish-load'))
  mainWindow.webContents.on('did-fail-load', (_event, code, description, url) => {
    log('renderer did-fail-load |', code, description, url)
  })
  mainWindow.webContents.on('render-process-gone', (_event, details) => {
    log('renderer process gone |', details.reason, details.exitCode)
  })
  mainWindow.once('ready-to-show', () => {
    if (!START_HIDDEN) show_window()
  })
  identity.apply_window(mainWindow)
  mainWindow.loadURL(URL)

  // 外链走系统浏览器，别在壳里打开
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (['https:', 'http:'].includes(new URL(url).protocol)) void shell.openExternal(url)
    return { action: 'deny' }
  })
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (url === new URL(URL).href) return
    event.preventDefault()
    if (['https:', 'http:'].includes(new URL(url).protocol)) void shell.openExternal(url)
  })

  // 关键：叉叉 = 最小化到托盘，不退出
  mainWindow.on('close', event => {
    if (quitting) return
    event.preventDefault()
    mainWindow.hide()
    if (tray) tray.displayBalloon?.({
      title: identity.name,
      content: '已最小化到托盘；右击托盘图标可以退出。',
      icon,
    })
  })
  mainWindow.on('closed', () => { mainWindow = null })
  // 页面/渲染进程出问题要留痕（否则窗口白屏也查不到原因）
  mainWindow.webContents.on('did-fail-load', (_event, code, description, url) =>
    log('did-fail-load', code, description, url))
  mainWindow.webContents.on('render-process-gone', (_event, details) =>
    log('render-process-gone', JSON.stringify(details)))
  mainWindow.webContents.on('console-message', (_event, level, message) => {
    if (level >= 2) log('renderer console:', message)
  })
  // 关闭 = 隐藏到托盘（见上面 close 处理）；这里只记录，便于确认行为生效
  mainWindow.on('hide', () => log('window hidden (minimized to tray)'))
}

/** 显示窗口（没有就重建）。 */
function show_window() {
  if (mainWindow === null) create_window()
  else {
    if (mainWindow.isMinimized()) mainWindow.restore()
    mainWindow.show()
    mainWindow.focus()
  }
}

// ── 托盘 ───────────────────────────────────────────────────────────────────

function create_tray() {
  tray = new Tray(icon)
  tray.setToolTip(identity.name)
  // 右击托盘图标 → 这个菜单（里面有"退出"）
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: '打开 SynLove', click: show_window },
    { type: 'separator' },
    {
      label: '重启后端服务（harness）',
      click: async () => {
        const ok = await ensure_server()
        if (!ok.ok) return
        try {
          await NodeHttpClient.request(`${URL}/api/service`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'restart' }),
          })
        } catch { /* 服务没起来就算了，用户可以在界面里重试 */ }
        show_window()
      },
    },
    { type: 'separator' },
    {
      label: '退出界面（后台继续运行）',
      click: () => { quitting = true; app.quit() },
    },
    {
      label: '停止系统并退出',
      click: async (item) => {
        if (shutdown.running) return
        item.enabled = false
        item.label = '正在停止系统…'
        tray?.setToolTip('SynLove 正在停止系统')
        try {
          await shutdown.stop_system()
          quitting = true
          app.quit()
        } catch (error) {
          log('完整退出失败：', String(error))
          item.enabled = true
          item.label = '停止系统并退出'
          tray?.setToolTip('SynLove 完整退出未确认')
          dialog.showErrorBox('SynLove 完整退出未确认', `${String(error)}\n请检查 Facts 服务和 console/electron.log。`)
        }
      },
    },
  ]))
  // 左击：显示窗口
  tray.on('click', show_window)
}

// ── 控制台服务观测 ────────────────────────────────────────────────────────

/** 无参数；以身份健康接口判断独立控制台 HTTP 服务是否可用。 */
async function console_api_alive() {
  try {
    const response = await NodeHttpClient.request(`${URL}/health`, {
      signal: AbortSignal.timeout(3000), cache: 'no-store',
    })
    if (!response.ok) return false
    const value = await response.json()
    return value.ok === true && value.service === 'console' && value.protocol === 1
  } catch { return false }
}

// ── 生命周期 ───────────────────────────────────────────────────────────────

// 只允许一个实例：重复启动时把已有窗口叫出来
if (!app.requestSingleInstanceLock()) {
  app.quit()
} else {
  app.on('second-instance', () => {
    show_window()
    void startup.request_start()
  })

  app.whenReady().then(async () => {
    identity.register_shortcut()
    log('app ready; electron', process.versions.electron, 'port', PORT)
    create_tray()
    const result = await ensure_server()
    log('server ready =', result.ok, '|', result.detail.slice(0, 200))
    if (!result.ok) {
      // 服务未就绪时记下独立宿主状态并退出；恢复由 Facts 看门狗负责。
      const reason = String(result.detail || '未知原因')
      log('控制台启动失败：', reason.slice(0, 1200))
      try {
        writeFileSync(join(HERE, '..', 'runtime', 'console-startup-error.log'),
          `${new Date().toISOString()}\n${reason}\n`, 'utf8')
      } catch { /* 写不进去也不影响退出 */ }
      try { tray?.setToolTip('SynLove 启动失败，详情见 runtime/console-startup-error.log') } catch { /* 托盘可能还没建好 */ }
      quitting = true
      app.quit()
      return
    }
    create_window()
    void startup.request_start()
    if (START_HIDDEN) {
      // 开机自启：静默驻留托盘（用户点托盘图标即可唤出）
      mainWindow.hide()
      log('started hidden (autostart)')
    }
  })

  app.on('window-all-closed', () => {
    // 有托盘，不随窗口关闭而退出（这正是"叉叉只是最小化"的效果）
  })

  app.on('before-quit', () => { quitting = true })
}

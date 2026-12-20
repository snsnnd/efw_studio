// Electron 主进程：以 stdio 启动 Python 服务，把 JSON Lines 转成 IPC；
// 渲染进程只经 preload 的白名单方法调用。界面代码与浏览器版一致。
import { app, BrowserWindow, dialog, ipcMain, shell } from 'electron';
import { spawn } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { createInterface } from 'node:readline';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');

/** 白名单：由 protocol.json 生成，避免与 Python Service 方法表漂移。 */
const protocol = JSON.parse(readFileSync(join(root, 'protocol.json'), 'utf8'));
if (!Array.isArray(protocol.methods)) throw new Error('protocol.json 缺少 methods 数组');
const METHODS = new Set(protocol.methods);

let backend = null;
let seq = 0;
const pending = new Map();
const windows = new Set();

function startBackend() {
  // Windows 用 .venv-win，Linux/WSL 仍走 uv + .venv：两个环境可以并存，互不覆盖。
  const winPython = join(root, '.venv-win', 'Scripts', 'python.exe');
  const child = process.platform === 'win32' && existsSync(winPython)
    ? spawn(winPython, ['-m', 'efw_studio.server'], {
      stdio: ['pipe', 'pipe', 'pipe'],
      cwd: root,
      windowsHide: true,
    })
    : spawn('uv', ['run', 'python', '-m', 'efw_studio.server'], {
      stdio: ['pipe', 'pipe', 'pipe'],
      cwd: root,
      windowsHide: true,
    });
  child.stderr.on('data', (chunk) => console.error('[backend]', String(chunk).trimEnd()));
  createInterface({ input: child.stdout }).on('line', (line) => {
    let msg;
    try { msg = JSON.parse(line); } catch { console.error('[backend] 忽略非协议输出：', line.slice(0, 200)); return; }
    if (msg.id != null && pending.has(msg.id)) {
      const done = pending.get(msg.id);
      pending.delete(msg.id);
      done(msg);
    } else if (msg.event) {
      for (const win of windows) {
        if (!win.isDestroyed()) win.webContents.send('efw:event', msg);
      }
    }
  });
  child.on('exit', (code) => {
    console.error(`[backend] 退出：${code}`);
    for (const done of pending.values()) done({ error: { code: 'INTERNAL', message: '后端服务已退出' } });
    pending.clear();
    backend = null;
  });
  child.on('error', (err) => console.error('[backend] 无法启动：', err.message));
  backend = child;
}

function stopBackend() {
  if (!backend) return;
  backend.kill();
  backend = null;
}

function rpcError(code, message) {
  return { code, message };
}

function call(method, params = {}) {
  return new Promise((resolve, reject) => {
    if (!METHODS.has(method)) { reject(rpcError('BAD_METHOD', `不允许的方法：${method}`)); return; }
    if (!backend) { reject(rpcError('INTERNAL', '后端服务未启动')); return; }
    const id = ++seq;
    pending.set(id, (msg) => (msg.error
      ? reject(rpcError(String(msg.error.code ?? 'INTERNAL'), String(msg.error.message ?? '后端请求失败')))
      : resolve(msg.result)));
    backend.stdin.write(JSON.stringify({ id, method, params }) + '\n');
  });
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1024,
    minHeight: 680,
    backgroundColor: '#14161a',
    title: 'EFW Studio',
    webPreferences: {
      preload: join(here, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  windows.add(win);
  void win.webContents.setVisualZoomLevelLimits(1, 1);
  win.on('closed', () => windows.delete(win));
  win.webContents.on('will-prevent-unload', (event) => {
    const choice = dialog.showMessageBoxSync(win, {
      type: 'warning',
      title: '尚有未保存的更改',
      message: '离开可能丢失尚未保存的更改。',
      detail: '请留在编辑器中等待保存完成或处理冲突，或明确选择放弃更改。',
      buttons: ['留在编辑器', '放弃更改并离开'],
      defaultId: 0,
      cancelId: 0,
      noLink: true,
    });
    // Electron 中 preventDefault() 表示允许忽略渲染进程的离开阻止。
    if (choice === 1) event.preventDefault();
  });
  // 外部链接交给系统浏览器，窗口内只允许自己的页面
  win.webContents.setWindowOpenHandler(({ url }) => { void shell.openExternal(url); return { action: 'deny' }; });
  if (process.env.EFW_DEV_URL) void win.loadURL(process.env.EFW_DEV_URL);
  else void win.loadFile(join(here, '..', 'dist', 'index.html'));
  return win;
}

ipcMain.handle('efw:call', async (_e, method, params) => call(method, params));
ipcMain.handle('efw:pickDirectory', async () => {
  const win = BrowserWindow.getFocusedWindow() ?? BrowserWindow.getAllWindows()[0];
  const result = await dialog.showOpenDialog(win, { properties: ['openDirectory', 'createDirectory'] });
  return result.canceled ? null : result.filePaths[0];
});

app.whenReady().then(() => {
  startBackend();
  createWindow();
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  stopBackend();
  if (process.platform !== 'darwin') app.quit();
});
app.on('will-quit', stopBackend);

import { randomBytes } from 'node:crypto'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createServer } from 'vite'
import { setTimeout as sleep } from 'node:timers/promises'

// Own both servers. An existing dev service must never receive test traffic.
export default async function setup() {
  const vite = await createServer({
    mode: 'isolated',
    logLevel: 'error',
    server: {
      port: 18283,
      proxy: {
        '/api/v1/playground/': { target: 'http://127.0.0.1:18280' },
        '^/api/v1/admin/models/[^/]+/probe$': { target: 'http://127.0.0.1:18280' },
        '/api': { target: 'http://127.0.0.1:18282' },
      },
    },
  })
  await vite.listen()
  process.env.HX_FRONTEND_ORIGIN = 'http://127.0.0.1:18283'
  process.env.HX_BROWSER_INITIAL = randomBytes(24).toString('hex')
  process.env.HX_BROWSER_SUFFIX = randomBytes(6).toString('hex')
  const executable = process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python'
  const backend = spawn(executable, ['tests/e2e_server.py'], {
    cwd: '../backend',
    stdio: ['pipe', 'inherit', 'inherit'],
    windowsHide: true,
  })
  const done = once(backend, 'exit')
  const close = async () => {
    if (backend.exitCode === null) backend.stdin.end()
    await vite.close()
    await done
  }
  try {
    const deadline = Date.now() + 90000
    while (Date.now() < deadline && backend.exitCode === null) {
      const response = await fetch('http://127.0.0.1:18282/internal/ready', {
        signal: AbortSignal.timeout(2000),
      }).catch(() => null)
      if (response?.ok && response.headers.get('x-hx-fixture') === process.env.HX_BROWSER_SUFFIX)
        return close
      await sleep(250)
    }
    throw new Error('本机测试后端未就绪，请检查测试库、迁移及端口是否被占用')
  } catch (e) {
    await close()
    throw e
  }
}

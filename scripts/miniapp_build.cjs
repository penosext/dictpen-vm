// 供 watch_source.py 使用。仅在私有副本构建，保留 Node 依赖，但每轮重新加载 SDK 工程状态。
'use strict'
const path = require('node:path')
const fs = require('node:fs')
const readline = require('node:readline')
const sdk = fs.realpathSync(process.argv[2])
const sdkSource = fs.realpathSync(path.join(sdk, 'src'))
const base = fs.realpathSync(process.cwd())
const read = name => require(path.join(sdkSource, name))

function reset(root) {
  // appinfo、share、rollup 插件和工程 JSON 都持有本轮数据。
  const belongs = file => file && (file.startsWith(sdkSource + path.sep) ||
    file.startsWith(root + path.sep))
  for (const [file, cached] of Object.entries(require.cache)) {
    if (belongs(file)) delete require.cache[file]
    else cached.children = cached.children.filter(c => !belongs(c.filename))
  }
}

async function build(name) {
  if (!/^edit-[a-z0-9_-]+$/.test(name)) throw new Error('临时项目名无效')
  const root = fs.realpathSync(path.join(base, name))
  if (path.dirname(root) !== base) throw new Error('临时项目位置无效')
  process.chdir(root)
  try {
    const info = read('libs/appinfo')
    if (!await info.init(root) || !info.isValidRoot()) throw new Error('SDK 无法加载工程')
    const archive = info.getAmrPath()
    if (path.dirname(archive) !== root || path.extname(archive) !== '.amr') {
      throw new Error('SDK 输出路径异常')
    }
    for (const dir of [info.getFalconBuildDir(), info.getBuildTempFileDir()]) {
      if (path.dirname(dir) !== root) throw new Error('SDK 临时路径异常')
      fs.mkdirSync(dir, {recursive: true})
    }
    await read('steps/build')({minify: false, mock: false, env: 'production'})
    await read('steps/manifest').generate()
    await read('steps/pack').pack()
    if (fs.realpathSync(archive) !== archive) throw new Error('输出包位置异常')
    fs.renameSync(archive, path.join(root, 'result.amr'))
  } finally {
    process.chdir(base)
    reset(root)
  }
}

async function run() {
  const reader = readline.createInterface({input: process.stdin, crlfDelay: Infinity})
  for await (const line of reader) {
    await build(line)
    process.stdout.write('\n@@VM_COMPILED ' + line + '\n')
  }
}
run().catch(error => {
  console.error(error.message || 'SDK 构建失败')
  process.exitCode = 1
  process.stdin.destroy()
})

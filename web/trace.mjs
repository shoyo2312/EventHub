// Which line of the source a report of a broken page means. On the commit that was deployed:
//   npm run trace -- "at /assets/index-BuvohU8m.js:12:51494"
import { execSync } from 'node:child_process'
import { readdirSync, readFileSync } from 'node:fs'
import { SourceMap } from 'node:module'

const [, name, line, column] = process.argv[2]?.match(/assets\/(.+)-[\w-]{8}\.js:(\d+):(\d+)/) ?? []
if (!name) throw new Error('Give the place from the report: "at /assets/index-BuvohU8m.js:12:51494"')
const dir = 'node_modules/.trace'
execSync(`npx vite build --sourcemap --emptyOutDir --outDir ${dir}`, { stdio: 'ignore' })
const file = readdirSync(`${dir}/assets`).find((f) => f.endsWith('.js.map') && f.slice(0, -16) === name)
const { originalSource, originalLine, originalColumn } = new SourceMap(
  JSON.parse(readFileSync(`${dir}/assets/${file}`, 'utf8')),
).findEntry(line - 1, column - 1)
console.log(`${originalSource.replace(/^(\.\.\/)+/, '')}:${originalLine + 1}:${originalColumn + 1}`)

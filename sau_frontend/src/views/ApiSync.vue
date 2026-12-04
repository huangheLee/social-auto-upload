<template>
  <main class="api-sync">
    <el-tabs v-model="active" aria-label="发布接口">
      <el-tab-pane v-for="(label, key) in tabLabels" :key="key" :label="label" :name="key" lazy>
        <template v-if="active === key">
          <section class="api-section" :aria-labelledby="`endpoint-${key}`">
            <h2 :id="`endpoint-${key}`">{{ current.title }}</h2>
            <div class="endpoint"><strong>POST</strong><code>{{ current.path }}</code></div>
            <p>{{ current.summary }}</p>
            <p>请求使用 <code>multipart/form-data</code>，发送 <code>X-SAU-Web: 1</code> 请求头、<code>confirmed=1</code> 表单字段和 JSON 文本 <code>config</code>。开启工作台登录时，使用登录取得的会话 Cookie。</p>

            <h3>配置字段</h3>
            <dl class="fields">
              <template v-for="[name, description] in commonFields.concat(current.fields)" :key="name">
                <dt><code>{{ name }}</code></dt>
                <dd>{{ description }}</dd>
              </template>
            </dl>

            <h3>文件字段</h3>
            <dl class="fields">
              <template v-for="[name, description] in current.files" :key="name">
                <dt><code>{{ name }}</code></dt>
                <dd>{{ description }}</dd>
              </template>
            </dl>

            <h3>返回与任务状态</h3>
            <p>{{ current.response }} 使用 <code>GET /web/jobs/&lt;id&gt;</code> 查询 <code>state</code>、各账号的 <code>targets</code> 和任务 <code>log</code>。</p>
            <p>平台、分组或素材校验失败返回 <code>400</code>，未登录返回 <code>401</code>，队列满返回 <code>409</code>。</p>
          </section>

          <section class="api-section examples" :aria-labelledby="`curl-${key}`">
            <h2 :id="`curl-${key}`">curl 示例</h2>
            <p>在 Bash 中按顺序运行示例。先登录并查看账号清单，再用实际的分组 ID、账号别名和本地文件替换发布示例中的值。执行发布命令会提交真实任务。</p>
            <p>发布队列中的「复制发布命令」调用同一发布接口，通过一次性凭证复用该任务。命令可在 15 分钟内执行一次，素材随原任务保留。</p>
            <article v-for="example in examples" :key="example.key" class="example">
              <div class="example-heading">
                <h3>{{ example.title }}</h3>
                <el-button text @click="copy(example.code)">复制命令</el-button>
              </div>
              <pre><code>{{ example.code }}</code></pre>
            </article>
          </section>
        </template>
      </el-tab-pane>
    </el-tabs>
  </main>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'

const active = ref('video')
const tabLabels = { video: '视频', note: '图文' }
const baseUrl = window.location.origin
const apiUrl = new URL(import.meta.env.VITE_API_BASE_URL || '/', baseUrl).href.replace(/\/$/, '') + '/web'

const commonFields = [
  ['platforms', '必填。平台标识数组，例如 tencent、douyin、xiaohongshu、kuaishou、wechat。可从 GET /web/catalog 查看支持的操作。'],
  ['groups', '必填。数字分组 ID 数组，0 代表未分组。通过 GET /web/account-maintenance 获取分组和账号。'],
  ['targets', '必填。每项为 [平台标识, 账号别名]。必须与所选平台和分组中的全部匹配账号一致。'],
  ['advanced', '可选。按平台标识设置额外参数，字段名可通过 GET /web/catalog 查看对应发布操作。'],
]

const docs = {
  video: {
    title: '批量发布视频',
    path: '/web/video-batches',
    summary: '一次提交 1–12 条视频。每条视频为每个选定账号创建一个任务，按顺序发布。',
    fields: [
      ['rows', '必填。每行必须有 title，可填写 desc、video_url、cover_url 和以秒为单位的 duration。视频素材在文件上传与视频直链之间二选一，封面可省略。'],
      ['shared', '可选。所有视频共用的声明 declaration 和合集 collection，只传给支持对应字段的平台。'],
    ],
    files: [
      ['video.<行号>', '每行的视频文件。行号从 0 开始，例如 video.0。该行使用 video_url 时省略。'],
      ['cover.<行号>', '可选封面文件，例如 cover.0。也可通过该行 cover_url 提供公开的 JPG、PNG、WebP 或 GIF 图片直链。'],
      ['file.<平台>.<字段>', '可选的平台专用文件，例如 file.tencent.thumbnail_portrait，适用于该批次所有视频。'],
    ],
    response: '成功提交返回 202 和任务数组。先按视频行排序，再按发布账号排序，每项包含 id。',
    config: {
      platforms: ['douyin', 'xiaohongshu'],
      groups: [1],
      targets: [['douyin', '抖音长夜'], ['xiaohongshu', '小红书长夜']],
      rows: [
        { title: '视频标题一', desc: '第一条视频的介绍' },
        { title: '视频标题二', desc: '第二条视频的介绍' },
      ],
    },
    formFiles: ['video.0=@./video-1.mp4', 'cover.0=@./cover-1.jpg', 'video.1=@./video-2.mp4'],
  },
  note: {
    title: '批量发布图文',
    path: '/web/note-batches',
    summary: '将一份图文投递给多个账号。图片图文平台使用说明文字和图片，文章平台可以使用正文或原稿。',
    fields: [
      ['title', '必填。作品标题，长度限制取决于所选平台。'],
      ['body', '纯文本正文。使用图片图文平台时，正文取自此字段。'],
      ['html', '可选。提供给文章平台的 HTML 正文。文章平台优先使用 original，再使用 html 或 body。'],
    ],
    files: [
      ['cover', '可选封面。图片图文任务中会作为首图。'],
      ['images', '追加图片。可重复传入，按传入顺序排列；图片图文平台至少需要一张图片。'],
      ['inline_images', '可重复传入的正文配图。HTML 使用 images/文件名 引用。'],
      ['original', '可选的 UTF-8 Markdown、HTML 或 TXT 原稿。'],
      ['attachments', '可重复传入的原稿配图，上传文件名须保留原稿引用的相对路径。'],
      ['file.<平台>.notef', '可选的平台专用正文文件，适用于提供 notef 字段的平台。'],
    ],
    response: '成功提交返回 202。单账号返回一个任务对象，多账号返回任务数组。使用各任务的 id 查询发布结果。',
    config: {
      platforms: ['wechat', 'xiaohongshu'],
      groups: [1],
      targets: [['wechat', '微信公众号长夜'], ['xiaohongshu', '小红书长夜']],
      title: '图文标题',
      body: '这里填写图文正文。',
    },
    formFiles: ['cover=@./cover.jpg', 'images=@./image-1.jpg', 'images=@./image-2.jpg'],
  },
}

const current = computed(() => docs[active.value])

function command(lines) {
  return lines.join(' \\\n  ')
}

const setup = [
  `BASE_URL='${baseUrl}'`,
  `API_URL='${apiUrl}'`,
  'COOKIE_JAR=$(mktemp)',
  '',
  'read -r -p "工作台用户名: " SAU_USER',
  'read -r -s -p "工作台密码: " SAU_PASSWORD',
  "printf '\\n'",
  command([
    'curl --fail-with-body -sS -c "$COOKIE_JAR"',
    '--data-urlencode "username=$SAU_USER"',
    '--data-urlencode "password=$SAU_PASSWORD"',
    '"$BASE_URL/sign-in"',
  ]),
  'unset SAU_USER SAU_PASSWORD',
  '',
  'curl --fail-with-body -sS -b "$COOKIE_JAR" "$API_URL/account-maintenance"',
  'curl --fail-with-body -sS -b "$COOKIE_JAR" "$API_URL/catalog"',
].join('\n')

const examples = computed(() => [
  { key: 'setup', title: '1. 登录并查询分组和账号', code: setup },
  {
    key: 'publish', title: '2. 提交发布任务',
    code: command([
      'curl --fail-with-body -sS -b "$COOKIE_JAR"',
      "-H 'X-SAU-Web: 1'",
      "--form-string 'confirmed=1'",
      `--form-string 'config=${JSON.stringify(current.value.config, null, 2)}'`,
      ...current.value.formFiles.map(field => `-F '${field}'`),
      `"$API_URL/${current.value.path.split('/').at(-1)}"`,
    ]),
  },
  {
    key: 'status', title: '3. 查询任务状态',
    code: [
      "JOB_ID='替换为提交响应中的 id'",
      'curl --fail-with-body -sS -b "$COOKIE_JAR" "$API_URL/jobs/$JOB_ID"',
    ].join('\n'),
  },
])

async function copy(code) {
  try {
    await navigator.clipboard.writeText(code)
    ElMessage.success('命令已复制')
  } catch {
    ElMessage.error('无法访问剪贴板，请选中命令后复制')
  }
}
</script>

<style scoped>
.api-sync { max-width: 960px; margin: 0 auto; color: #202939; }
h2 { font-size: 20px; margin: 0 0 14px; }
h3 { font-size: 15px; margin: 20px 0 10px; }
p, dd { font-size: 14px; line-height: 1.65; }
.api-section { padding: clamp(14px, 3vw, 26px); border: 1px solid #e3e8ef; border-radius: 12px; background: white; }
.api-section + .api-section { margin-top: 16px; }
.endpoint { display: flex; align-items: center; gap: 10px; }
.endpoint strong { padding: 4px 8px; border-radius: 5px; background: #e3f2f2; color: #12606a; font-size: 12px; }
.fields { display: grid; grid-template-columns: minmax(110px, 180px) minmax(0, 1fr); margin: 0; }
dt, dd { border-top: 1px solid #e8edf3; padding: 8px 6px; margin: 0; overflow-wrap: anywhere; }
code { font-family: ui-monospace, monospace; }
.example + .example { margin-top: 18px; }
.example-heading { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.example-heading h3 { margin: 0; }
pre { margin: 4px 0 0; padding: 14px; overflow: auto; border-radius: 8px; background: #172539; color: #edf3fb; font-size: 13px; line-height: 1.55; }
@media (max-width: 540px) {
  .fields { grid-template-columns: minmax(0, 1fr); }
  dt { padding-bottom: 0; }
  dd { border: 0; padding-top: 4px; }
}
</style>

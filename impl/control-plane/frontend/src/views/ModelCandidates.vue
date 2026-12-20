<template>
  <div class="candidate-page">
    <div class="page-header">
      <div>
        <h1>每日新模型</h1>
        <p>legacy 每天采集 ModelScope 模型信息。这里先看候选，再按需下载权重；下载后需加载服务才能跑分。</p>
      </div>
      <el-button type="primary" :loading="syncing" @click="syncManifest">同步 legacy 清单</el-button>
    </div>

    <el-alert title="当前跑分只支持带 config.json 与 Safetensors/PyTorch 权重的文本模型；GGUF、MLX、LoRA 等格式会被拦截。legacy 还需保留至少 10 GB 空间。" type="info" show-icon :closable="false" />
    <el-card shadow="never" class="candidate-card">
      <div class="filters">
        <el-input v-model="search" clearable placeholder="搜索模型仓库，例如 Qwen" @change="reload" />
        <el-select v-model="status" clearable placeholder="下载状态" @change="reload">
          <el-option label="待选择" value="discovered" />
          <el-option label="排队中" value="queued" />
          <el-option label="下载中" value="downloading" />
          <el-option label="已下载" value="downloaded" />
          <el-option label="失败" value="failed" />
          <el-option label="格式不兼容" value="unsupported" />
        </el-select>
      </div>
      <el-table v-loading="loading" :data="items" style="width: 100%">
        <el-table-column label="模型" min-width="260">
          <template #default="{ row }">
            <a class="repo-link" :href="row.url" target="_blank" rel="noopener noreferrer">{{ row.repo_id }}</a>
            <div class="subtext">{{ row.task || '未分类' }} · {{ row.license || '许可待确认' }}</div>
          </template>
        </el-table-column>
        <el-table-column label="权重大小" width="120">
          <template #default="{ row }">{{ formatSize(row.file_size) }}</template>
        </el-table-column>
        <el-table-column prop="downloads" label="下载量" width="110" />
        <el-table-column label="更新于" width="180">
          <template #default="{ row }">{{ row.last_modified ? new Date(row.last_modified).toLocaleDateString('zh-CN') : '—' }}</template>
        </el-table-column>
        <el-table-column label="状态" width="130">
          <template #default="{ row }">
            <el-tooltip v-if="row.status === 'unsupported' || row.metadata_json?.compatibility_reason" :content="row.error || row.metadata_json?.compatibility_reason" placement="top">
              <el-tag type="info">当前不可评测</el-tag>
            </el-tooltip>
            <el-tooltip v-else-if="row.error" :content="row.error" placement="top">
              <el-tag type="danger">下载失败</el-tag>
            </el-tooltip>
            <el-tag v-else :type="statusTone(row.status)">{{ statusLabel(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="140" fixed="right">
          <template #default="{ row }">
            <el-button v-if="row.status === 'downloaded'" link type="success" @click="router.push('/models')">查看资产</el-button>
            <el-button v-else link type="primary" :disabled="row.gated || !row.file_size || !!row.metadata_json?.compatibility_reason || ['queued', 'downloading', 'unsupported'].includes(row.status)" @click="download(row)">
              {{ row.gated ? '需授权' : row.status === 'unsupported' || row.metadata_json?.compatibility_reason ? '格式不支持' : '下载到 legacy' }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!loading && !items.length" description="暂无候选；请同步 legacy 每日清单" />
      <el-pagination v-model:current-page="page" :page-size="30" :total="total" layout="total, prev, pager, next" class="pagination" @current-change="load" />
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { candidateApi, type Candidate } from '@/api/candidates'

const router = useRouter()
const items = ref<Candidate[]>([])
const loading = ref(false)
const syncing = ref(false)
const search = ref('')
const status = ref('')
const page = ref(1)
const total = ref(0)
let timer: number | undefined

const formatSize = (size: number) => size ? `${(size / 1_000_000_000).toFixed(1)} GB` : '未知'
const statusLabel = (value: string) => ({ discovered: '待选择', queued: '排队中', downloading: '下载中', downloaded: '已下载', failed: '失败', unsupported: '格式不兼容' }[value] || value)
const statusTone = (value: string) => ({ discovered: 'info', queued: 'warning', downloading: 'warning', downloaded: 'success', failed: 'danger', unsupported: 'info' }[value] || 'info') as 'info' | 'warning' | 'success' | 'danger'

async function load() {
  loading.value = true
  try {
    const response = await candidateApi.list({ page: page.value, page_size: 30, search: search.value || undefined, status: status.value || undefined })
    items.value = response.data.items
    total.value = response.data.total
  } finally {
    loading.value = false
  }
}
function reload() { page.value = 1; load() }
async function syncManifest() {
  syncing.value = true
  try {
    const response = await candidateApi.sync()
    ElMessage.success(`已同步：新增 ${response.data.added}，更新 ${response.data.updated}`)
    await load()
  } finally { syncing.value = false }
}
async function download(row: any) {
  await ElMessageBox.confirm(`将 ${row.repo_id} 下载到 legacy，来源标注约 ${formatSize(row.file_size)}。下载后仍需加载服务才能评测。`, '确认下载', { type: 'warning' })
  await candidateApi.download(row.id)
  ElMessage.success('已加入下载队列')
  await load()
}
onMounted(() => { load(); timer = window.setInterval(() => { if (items.value.some(x => ['queued', 'downloading'].includes(x.status))) load() }, 10000) })
onUnmounted(() => { if (timer) window.clearInterval(timer) })
</script>

<style scoped lang="scss">
.page-header { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 20px; flex-wrap: wrap; }
.page-header h1 { margin: 0 0 6px; color: #f8fafc; font-size: 26px; }
.page-header p, .subtext { color: var(--text-muted); font-size: 13px; }
.page-header p { margin: 0; }
.candidate-card { margin-top: 16px; }
.filters { display: flex; gap: 12px; margin-bottom: 18px; }
.filters .el-input { max-width: 400px; }
.filters .el-select { width: 170px; }
.repo-link { color: var(--el-color-primary); text-decoration: none; font-weight: 600; }
.repo-link:hover { text-decoration: underline; }
.subtext { margin-top: 4px; }
.pagination { justify-content: flex-end; margin-top: 18px; }
@media (max-width: 640px) { .filters { flex-direction: column; } .filters .el-input, .filters .el-select { width: 100%; max-width: none; } }
</style>

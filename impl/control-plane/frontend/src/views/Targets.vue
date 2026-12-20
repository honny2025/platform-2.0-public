<template>
  <div class="targets-page">
    <div class="page-header">
      <div>
        <span class="page-kicker">EVALUATION TARGETS</span>
        <h1>评测目标</h1>
        <p>统一管理跑分目标：手机集群、OpenAI 兼容端点。旧的 SSH legacy 单目标配置已被本页面取代。</p>
      </div>
      <el-button type="primary" @click="openCreate">
        <el-icon><Plus /></el-icon> 新增目标
      </el-button>
    </div>

    <el-alert
      v-if="!apiKeyConfigured"
      type="warning"
      :closable="false"
      show-icon
      class="mb-16"
      title="尚未配置 API Key"
      description="控制面后端启用了 X-API-Key 鉴权，未配置时目标列表与保存操作都会被拒绝。请点击右上角「API Key」填写。"
    />

    <el-alert
      v-if="loadError"
      type="error"
      :closable="false"
      show-icon
      class="mb-16"
      :title="loadError"
      description="请确认后端已迁移到 8010 端口并已启动。"
    />

    <el-card shadow="never">
      <el-table :data="targets" v-loading="loading" stripe style="width: 100%">
        <el-table-column prop="name" label="名称" min-width="150" show-overflow-tooltip />
        <el-table-column label="类型" width="230">
          <template #default="{ row }">
            <el-tag :type="kindTagType(row.kind)" effect="plain" size="small">
              {{ kindLabel(row) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="接入地址" min-width="220" show-overflow-tooltip>
          <template #default="{ row }">
            <code>{{ describeAddress(asTarget(row)) }}</code>
          </template>
        </el-table-column>
        <el-table-column label="密钥" width="100" align="center">
          <template #default="{ row }">
            <el-tag v-if="secretConfigured(asTarget(row))" type="success" size="small" effect="plain">已配置</el-tag>
            <el-tag v-else type="info" size="small" effect="plain">未配置</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="启用" width="90" align="center">
          <template #default="{ row }">
            <el-switch
              :model-value="row.enabled"
              :loading="togglingId === row.id"
              @change="(value: any) => toggleEnabled(asTarget(row), value)"
            />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="230" align="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="runTest(asTarget(row))">连通性测试</el-button>
            <el-button link type="primary" @click="openEdit(asTarget(row))">编辑</el-button>
            <el-button link type="danger" @click="removeTarget(asTarget(row))">删除</el-button>
          </template>
        </el-table-column>
        <template #empty>
          <div class="empty-hint">
            暂无评测目标。发起跑分前必须先创建至少一个目标。
            <el-button type="primary" link @click="openCreate">+ 新增目标</el-button>
          </div>
        </template>
      </el-table>
    </el-card>

    <!-- 新增 / 编辑对话框 -->
    <el-dialog
      v-model="dialogVisible"
      :title="editingId === null ? '新增评测目标' : '编辑评测目标'"
      width="680px"
      :close-on-click-modal="false"
    >
      <el-form :model="form" label-width="130px" size="default">
        <el-form-item label="目标名称" required>
          <el-input v-model="form.name" placeholder="例如：legacy 集群 / 本机 llama-server" />
        </el-form-item>

        <el-form-item label="目标类型" required>
          <el-select v-model="form.kind" style="width: 100%" :disabled="editingId !== null">
            <el-option label="手机集群 (edge_cluster)" value="edge_cluster" />
            <el-option label="OpenAI 兼容端点 (openai)" value="openai" />
            <el-option label="SSH legacy（旧版，不推荐）" value="ssh_309" />
          </el-select>
          <div class="form-hint">类型决定后端用哪个驱动（契约 3.2）。SSH legacy 为旧版链路，仅保留兼容。</div>
        </el-form-item>

        <el-form-item label="启用">
          <el-switch v-model="form.enabled" />
          <div class="form-hint">停用后该目标不会出现在「发起跑分」的目标列表里。</div>
        </el-form-item>

        <!-- edge_cluster -->
        <template v-if="form.kind === 'edge_cluster'">
          <el-divider content-position="left"><span class="divider-title">手机集群</span></el-divider>
          <el-form-item label="集群地址" required>
            <el-input v-model="form.base_url" placeholder="http://192.168.1.100:8000" />
          </el-form-item>
          <el-form-item label="集群共享令牌">
            <el-input
              v-model="form.token"
              type="password"
              show-password
              clearable
              :placeholder="secretHint('token')"
            />
            <div class="form-hint">写入后不回显；编辑时留空表示不修改已保存的令牌。</div>
          </el-form-item>
          <el-row :gutter="16">
            <el-col :span="14">
              <el-form-item label="默认节点策略">
                <el-select v-model="form.node_strategy" style="width: 100%">
                  <el-option label="最闲节点优先 (least_loaded)" value="least_loaded" />
                  <el-option label="首个可用节点 (first_available)" value="first_available" />
                  <el-option label="随机节点 (random)" value="random" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :span="10">
              <el-form-item label="最大节点数">
                <el-input-number v-model="form.max_nodes" :min="1" :max="64" style="width: 100%" />
              </el-form-item>
            </el-col>
          </el-row>
        </template>

        <!-- openai -->
        <template v-else-if="form.kind === 'openai'">
          <el-divider content-position="left"><span class="divider-title">OpenAI 兼容端点</span></el-divider>
          <el-form-item label="Base URL" required>
            <el-input v-model="form.base_url" placeholder="http://127.0.0.1:8080/v1" />
            <div class="form-hint">可指向 PC 本机 llama-server、legacy 上的 vLLM 或任意 OpenAI 兼容端点。</div>
          </el-form-item>
          <el-form-item label="API Key">
            <el-input
              v-model="form.api_key"
              type="password"
              show-password
              clearable
              :placeholder="secretHint('api_key')"
            />
            <div class="form-hint">写入后不回显；编辑时留空表示不修改已保存的密钥。</div>
          </el-form-item>
          <el-form-item label="served_model_id">
            <el-input v-model="form.served_model_id" placeholder="例如 Qwen2.5-7B-Instruct" />
            <div class="form-hint">OpenAI 协议里的 model 名；留空则使用所选模型台账里的 served_model_id。</div>
          </el-form-item>
        </template>

        <!-- ssh_309 -->
        <template v-else>
          <el-divider content-position="left"><span class="divider-title">SSH legacy（旧版，不推荐）</span></el-divider>
          <el-alert
            type="warning"
            :closable="false"
            show-icon
            class="mb-16"
            title="该驱动已标记为 deprecated"
            description="旧的 SSH legacy 方案功能受限且不再维护。新场景请改用手机集群或 OpenAI 兼容端点目标。"
          />
          <el-row :gutter="16">
            <el-col :span="16">
              <el-form-item label="服务器地址" required>
                <el-input v-model="form.host" placeholder="192.0.2.14" />
              </el-form-item>
            </el-col>
            <el-col :span="8">
              <el-form-item label="SSH 端口">
                <el-input-number v-model="form.port" :min="1" :max="65535" style="width: 100%" />
              </el-form-item>
            </el-col>
          </el-row>
          <el-row :gutter="16">
            <el-col :span="12">
              <el-form-item label="用户名">
                <el-input v-model="form.username" placeholder="root" />
              </el-form-item>
            </el-col>
            <el-col :span="12">
              <el-form-item label="复用已有服务">
                <el-switch v-model="form.reuse_existing_server" />
              </el-form-item>
            </el-col>
          </el-row>
          <el-form-item label="远程工作区">
            <el-input v-model="form.workspace" placeholder="/opt/benchmark" />
          </el-form-item>
          <el-form-item label="Python 路径">
            <el-input v-model="form.python_path" placeholder="/opt/benchmark/venv/bin/python" />
          </el-form-item>
          <el-form-item label="评测脚本路径">
            <el-input v-model="form.script_path" placeholder="/opt/benchmark/run.py" />
          </el-form-item>
        </template>
      </el-form>

      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'
import {
  TARGET_KIND_LABEL,
  targetApi,
  type Target,
  type TargetKind,
} from '@/api/targets'
import { apiKeyConfigured } from '@/api/auth'

const targets = ref<Target[]>([])
const loading = ref(false)
const saving = ref(false)
const loadError = ref('')
const togglingId = ref<number | null>(null)
const dialogVisible = ref(false)
const editingId = ref<number | null>(null)

const form = reactive({
  name: '',
  kind: 'edge_cluster' as TargetKind,
  enabled: true,
  base_url: '',
  token: '',
  node_strategy: 'least_loaded' as 'least_loaded' | 'first_available' | 'random',
  max_nodes: 1,
  api_key: '',
  served_model_id: '',
  host: '',
  port: 22,
  username: 'root',
  workspace: '/opt/benchmark',
  python_path: '/opt/benchmark/venv/bin/python',
  script_path: '/opt/benchmark/run.py',
  reuse_existing_server: true,
})

function resetForm() {
  form.name = ''
  form.kind = 'edge_cluster'
  form.enabled = true
  form.base_url = ''
  form.token = ''
  form.node_strategy = 'least_loaded'
  form.max_nodes = 1
  form.api_key = ''
  form.served_model_id = ''
  form.host = ''
  form.port = 22
  form.username = 'root'
  form.workspace = '/opt/benchmark'
  form.python_path = '/opt/benchmark/venv/bin/python'
  form.script_path = '/opt/benchmark/run.py'
  form.reuse_existing_server = true
}

const loadTargets = async () => {
  loading.value = true
  loadError.value = ''
  try {
    targets.value = await targetApi.list()
  } catch (error) {
    console.error('Failed to load targets:', error)
    loadError.value = '加载评测目标失败'
  } finally {
    loading.value = false
  }
}

const kindTagType = (kind: TargetKind): 'success' | 'warning' | 'info' => {
  if (kind === 'edge_cluster') return 'success'
  if (kind === 'openai') return 'warning'
  return 'info'
}

// el-table 插槽给的 row 是 DefaultRow，这里统一收窄成 Target
const asTarget = (row: unknown): Target => row as Target

const kindLabel = (row: unknown): string => {
  const target = asTarget(row)
  return TARGET_KIND_LABEL[target.kind] || target.kind
}

const describeAddress = (row: Target): string => {
  const cfg = row.config_json || {}
  if (row.kind === 'ssh_309') return `ssh://${cfg.host || '-'}:${cfg.port || 22}`
  return cfg.base_url || '-'
}

const secretConfigured = (row: Target): boolean => {
  const cfg = row.config_json || {}
  if (row.secret_ref) return true
  if (row.kind === 'edge_cluster') return Boolean(cfg.token)
  if (row.kind === 'openai') return Boolean(cfg.api_key)
  return false
}

const secretHint = (field: 'token' | 'api_key'): string => {
  if (editingId.value === null) return '请输入（可留空）'
  const current = targets.value.find((t) => t.id === editingId.value)
  const cfg = current?.config_json || {}
  return cfg[field] ? '已保存（留空表示不修改）' : '未配置'
}

const openCreate = () => {
  editingId.value = null
  resetForm()
  dialogVisible.value = true
}

const openEdit = (row: Target) => {
  editingId.value = row.id
  resetForm()
  const cfg = row.config_json || {}
  form.name = row.name
  form.kind = row.kind
  form.enabled = row.enabled
  form.base_url = cfg.base_url || ''
  form.node_strategy = cfg.node_strategy || 'least_loaded'
  form.max_nodes = cfg.max_nodes ?? 1
  form.served_model_id = cfg.served_model_id || ''
  form.host = cfg.host || ''
  form.port = cfg.port ?? 22
  form.username = cfg.username || 'root'
  form.workspace = cfg.workspace || '/opt/benchmark'
  form.python_path = cfg.python_path || ''
  form.script_path = cfg.script_path || ''
  form.reuse_existing_server = cfg.reuse_existing_server ?? true
  // 密钥不回显：留空表示不修改已保存的值
  form.token = ''
  form.api_key = ''
  dialogVisible.value = true
}

const buildConfig = (): Record<string, any> => {
  if (form.kind === 'edge_cluster') {
    const config: Record<string, any> = {
      name: form.name,
      base_url: form.base_url.trim(),
      node_strategy: form.node_strategy,
      max_nodes: form.max_nodes,
    }
    // 写入后不回显；编辑时留空 => 不修改
    if (form.token.trim()) config.token = form.token.trim()
    return config
  }
  if (form.kind === 'openai') {
    const config: Record<string, any> = {
      name: form.name,
      base_url: form.base_url.trim(),
    }
    if (form.api_key.trim()) config.api_key = form.api_key.trim()
    if (form.served_model_id.trim()) config.served_model_id = form.served_model_id.trim()
    return config
  }
  return {
    name: form.name,
    host: form.host.trim(),
    port: form.port,
    username: form.username.trim(),
    workspace: form.workspace.trim(),
    python_path: form.python_path.trim(),
    script_path: form.script_path.trim(),
    reuse_existing_server: form.reuse_existing_server,
  }
}

const save = async () => {
  if (!form.name.trim()) {
    ElMessage.error('请填写目标名称')
    return
  }
  if (form.kind === 'edge_cluster' && !form.base_url.trim()) {
    ElMessage.error('请填写集群地址')
    return
  }
  if (form.kind === 'openai' && !form.base_url.trim()) {
    ElMessage.error('请填写 Base URL')
    return
  }
  if (form.kind === 'ssh_309' && !form.host.trim()) {
    ElMessage.error('请填写 legacy 服务器地址')
    return
  }

  saving.value = true
  try {
    const payload = {
      name: form.name.trim(),
      kind: form.kind,
      enabled: form.enabled,
      config_json: buildConfig(),
    }
    if (editingId.value === null) {
      await targetApi.create(payload)
      ElMessage.success('评测目标已创建')
    } else {
      await targetApi.update(editingId.value, payload)
      ElMessage.success('评测目标已更新')
    }
    dialogVisible.value = false
    await loadTargets()
  } catch (error) {
    console.error('Failed to save target:', error)
  } finally {
    saving.value = false
  }
}

const toggleEnabled = async (row: Target, value: boolean) => {
  togglingId.value = row.id
  try {
    await targetApi.update(row.id, { enabled: value })
    row.enabled = value
    ElMessage.success(value ? `目标「${row.name}」已启用` : `目标「${row.name}」已停用`)
  } catch (error) {
    console.error('Failed to toggle target:', error)
  } finally {
    togglingId.value = null
  }
}

const runTest = async (row: Target) => {
  try {
    const result = await targetApi.test(row.id)
    if (result.ok) ElMessage.success(`${row.name}：${result.message || '连通性正常'}`)
    else ElMessage.error(`${row.name}：${result.message || '连通性异常'}`)
  } catch (error) {
    console.error('Failed to test target:', error)
  }
}

const removeTarget = async (row: Target) => {
  try {
    await ElMessageBox.confirm(
      `确认删除评测目标「${row.name}」？已产生的实验记录不受影响。`,
      '删除目标',
      { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  try {
    await targetApi.remove(row.id)
    ElMessage.success('评测目标已删除')
    await loadTargets()
  } catch (error) {
    console.error('Failed to delete target:', error)
  }
}

onMounted(loadTargets)
</script>

<style scoped lang="scss">
.targets-page {
  max-width: 1180px;
  margin: 0 auto;

  .page-header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
    margin-bottom: 20px;

    .page-kicker {
      display: block;
      margin-bottom: 8px;
      color: var(--accent-cyan);
      font-size: 10px;
      font-weight: 800;
      letter-spacing: .15em;
    }

    h1 {
      margin: 0 0 8px;
      font-size: 30px;
      font-weight: 800;
      color: #f8fafc;
    }

    p {
      margin: 0;
      color: var(--text-muted);
      font-size: 14px;
    }
  }

  .divider-title {
    font-size: 14px;
    font-weight: 700;
    color: var(--accent-cyan);
  }

  .form-hint {
    font-size: 12px;
    color: var(--text-muted);
    margin-top: 4px;
    line-height: 1.5;
  }

  .empty-hint {
    padding: 18px 0;
    color: var(--text-muted);
    font-size: 13px;
  }

  code {
    padding: 2px 6px;
    background-color: var(--bg-surface);
    border-radius: 4px;
    font-family: 'Fira Code', monospace;
    font-size: 12px;
    color: var(--accent-cyan);
  }

  .mb-16 { margin-bottom: 16px; }
}
</style>

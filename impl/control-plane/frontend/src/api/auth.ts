import { computed, ref } from 'vue'

const STORAGE_KEY = 'wqbench.api_key'

function readStored(): string {
  try {
    return localStorage.getItem(STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

/** 当前生效的 API Key（契约 3.6：X-API-Key 中间件，密钥来自 WQBENCH_API_KEY）。 */
const apiKey = ref<string>(readStored())

/** 是否已配置 API Key；未配置时后端会拒绝所有需要鉴权的接口。 */
export const apiKeyConfigured = computed(() => apiKey.value.trim() !== '')

/** 全局鉴权弹窗开关：任一请求返回 401/403 时自动弹出，引导用户补齐密钥。 */
export const authDialogVisible = ref(false)

export function getApiKey(): string {
  return apiKey.value.trim()
}

/** 写入并持久化 API Key 到 localStorage；传空串表示清除。 */
export function setApiKey(value: string): void {
  const trimmed = (value || '').trim()
  apiKey.value = trimmed
  try {
    if (trimmed) localStorage.setItem(STORAGE_KEY, trimmed)
    else localStorage.removeItem(STORAGE_KEY)
  } catch {
    // 隐私模式 / 禁用存储时静默降级为内存态，刷新后需重新填写
  }
}

export function clearApiKey(): void {
  setApiKey('')
}

/** 请求鉴权失败时调用，弹出 API Key 配置框。 */
export function promptApiKey(): void {
  authDialogVisible.value = true
}

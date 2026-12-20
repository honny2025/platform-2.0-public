import { api } from './client'

export interface Model {
  id: number
  name: string
  model_type: string
  vendor: string
  params: string
  precision: string
  quantization: string
  /** 契约 3.1：path 改为 nullable（远端模型没有本地路径）。 */
  path?: string | null
  engine: string
  license: string
  revision: string
  priority: string
  status: string
  loaded_vram_gb: number
  /** 归属的评测目标；null 表示未绑定目标。 */
  target_id?: number | null
  /** 目标侧模型标识（OpenAI 协议里的 model 名）。 */
  external_id?: string | null
  served_model_id?: string | null
  /** 权重格式，如 gguf / safetensors。 */
  format?: string | null
  sha256?: string | null
  /** 来源：local|edge_cluster|ssh_309|manual */
  source?: string | null
  created_at: string
  updated_at: string
  metadata_json?: Record<string, unknown>
}

export interface ModelCreate {
  name: string
  model_type: string
  vendor?: string
  params?: string
  precision?: string
  quantization?: string
  path?: string
  engine?: string
  license?: string
  revision?: string
  priority?: string
  description?: string
  target_id?: number | null
  external_id?: string | null
  served_model_id?: string | null
  format?: string | null
  sha256?: string | null
  source?: string
}

export interface ModelUpdate extends Partial<ModelCreate> {
  status?: string
  loaded_vram_gb?: number
}

export interface ModelListResponse {
  items: Model[]
  total: number
  page: number
  page_size: number
}

export interface ModelActivation {
  id: number
  model_id: number
  status: 'queued' | 'running' | 'done' | 'failed'
  message: string
  error: string
  created_at: string
  finished_at: string | null
}

export const modelApi = {
  // 获取模型列表
  list: (params?: {
    page?: number
    page_size?: number
    model_type?: string
    vendor?: string
    priority?: string
    status?: string
    search?: string
    /** 按评测目标过滤（契约 3.1：models.target_id）。 */
    target_id?: number
  }) => {
    return api.get<ModelListResponse>('/models', { params })
  },

  // 获取模型详情
  get: (id: number) => {
    return api.get<Model>(`/models/${id}`)
  },

  // 创建模型
  create: (data: ModelCreate) => {
    return api.post<Model>('/models', data)
  },

  // 更新模型
  update: (id: number, data: ModelUpdate) => {
    return api.patch<Model>(`/models/${id}`, data)
  },

  // 删除模型
  delete: (id: number) => {
    return api.delete(`/models/${id}`)
  },

  // 获取统计信息
  stats: () => {
    return api.get('/models/stats/summary')
  },
  syncRemote: () => api.post<{ created: number; updated: number; skipped: { path: string; reason: string }[]; served_ids: string[]; free_bytes: number }>('/models/sync-remote'),
  activate: (id: number) => api.post<ModelActivation>(`/models/${id}/activate`),
  latestActivation: () => api.get<ModelActivation | null>('/models/activations/latest', { silent: true }),
}

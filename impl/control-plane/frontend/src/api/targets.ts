import { api } from './client'

/** 评测目标类型（契约 3.1：kind ∈ edge_cluster|openai|ssh_309）。 */
export type TargetKind = 'edge_cluster' | 'openai' | 'ssh_309'

export interface Target {
  id: number
  name: string
  kind: TargetKind
  enabled: boolean
  /** 非敏感配置；密钥类字段写入后由后端剥离，不回显。 */
  config_json: Record<string, any>
  /** 指向 backend/.secrets.json 的键名或环境变量名（契约 3.1）。 */
  secret_ref?: string | null
  created_at?: string
  updated_at?: string
}

/** 手机集群（edge-cluster）目标配置。 */
export interface EdgeClusterConfig {
  name?: string
  /** 集群服务端基址，例如 http://192.168.1.100:8000 */
  base_url: string
  /** 集群共享令牌；写入后不回显，编辑时留空表示不修改。 */
  token?: string
  /** 默认节点策略：least_loaded=最闲节点优先，first_available=首个可用，random=随机。 */
  node_strategy?: 'least_loaded' | 'first_available' | 'random'
  /** 本次跑分允许占用的最大节点数。 */
  max_nodes?: number
}

/** OpenAI 兼容端点目标（PC 本机 llama-server、legacy vLLM 直连等）。 */
export interface OpenAIConfig {
  name?: string
  base_url: string
  /** 写入后不回显，编辑时留空表示不修改。 */
  api_key?: string
  served_model_id?: string
}

/** 旧版 SSH legacy 目标（已废弃，仅保留兼容）。 */
export interface Ssh309Config {
  name?: string
  host: string
  port?: number
  username?: string
  workspace?: string
  python_path?: string
  script_path?: string
  reuse_existing_server?: boolean
}

export interface TargetCreate {
  name: string
  kind: TargetKind
  enabled?: boolean
  config_json: Record<string, any>
  secret_ref?: string | null
}

export type TargetUpdate = Partial<TargetCreate>

export interface TargetTestResult {
  ok: boolean
  message: string
  detail?: Record<string, any> | null
}

/**
 * 目标 CRUD 统一返回业务数据（不再包 axios 响应体），
 * 列表兼容后端返回裸数组或 { items: [...] } 两种形状。
 */
export const targetApi = {
  list: async (): Promise<Target[]> => {
    const r = await api.get<Target[] | { items?: Target[] }>('/targets')
    const data: any = r.data
    if (Array.isArray(data)) return data
    return data?.items ?? []
  },

  get: async (id: number): Promise<Target> => {
    const r = await api.get<Target>(`/targets/${id}`)
    return r.data
  },

  create: async (data: TargetCreate): Promise<Target> => {
    const r = await api.post<Target>('/targets', data)
    return r.data
  },

  update: async (id: number, data: TargetUpdate): Promise<Target> => {
    const r = await api.patch<Target>(`/targets/${id}`, data)
    return r.data
  },

  remove: async (id: number): Promise<void> => {
    await api.delete(`/targets/${id}`)
  },

  /** 连通性测试 */
  test: async (id: number): Promise<TargetTestResult> => {
    const r = await api.post<TargetTestResult>(`/targets/${id}/test`)
    return r.data
  },
}

export const TARGET_KIND_LABEL: Record<TargetKind, string> = {
  edge_cluster: '手机集群 (edge_cluster)',
  openai: 'OpenAI 兼容端点 (openai)',
  ssh_309: 'SSH legacy (旧版，不推荐)',
}

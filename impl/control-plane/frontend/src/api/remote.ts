import { api } from './client'

export interface RemoteConfig {
  enabled: boolean
  driver_type: 'ssh' | 'http'

  // SSH legacy 服务器配置 (方案 B - 根据 pasted_text_1791632477315.txt 标准规范)
  ssh_host: string
  ssh_port: number
  ssh_username: string
  ssh_password: string
  ssh_workspace: string
  ssh_python_path: string
  ssh_script_path: string
  reuse_existing_server: boolean

  // HTTP REST 接口模式配置
  base_url: string
  auth_token: string
  mode: 'poll' | 'push'
  callback_url: string
  submit_endpoint: string
  status_endpoint: string
  result_endpoint: string
  health_endpoint: string
  poll_interval_seconds: number
  request_timeout_seconds: number
  max_poll_minutes: number
  fallback_to_simulation: boolean
}

export interface HealthResult {
  ok: boolean
  message: string
}

export const remoteApi = {
  // 读取当前远程评测配置（token / SSH密码已脱敏）
  getConfig: () => {
    return api.get<RemoteConfig>('/remote/config')
  },

  // 保存远程评测配置（关泽在 UI 中填入 legacy 服务器真实 IP/密码）
  saveConfig: (data: RemoteConfig) => {
    return api.put<RemoteConfig>('/remote/config', data)
  },

  // 探测远程服务器 SSH/HTTP 连通性
  health: () => {
    return api.post<HealthResult>('/remote/health')
  },
}

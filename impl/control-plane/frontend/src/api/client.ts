import axios, { AxiosInstance, AxiosRequestConfig, AxiosResponse } from 'axios'
import { ElMessage } from 'element-plus'
import { getApiKey, promptApiKey } from './auth'

/**
 * 控制面后端基址（契约第 1 节）：后端由 8000 迁移到 8010。
 * - 开发模式走 Vite 代理（vite.config.ts 已指向 8010），用相对路径；
 * - 构建产物直连 8010，可用 VITE_API_BASE_URL 覆盖（Docker Compose 走该变量）。
 */
export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL
  || (import.meta.env.DEV ? '/api/v1' : 'http://localhost:8010/api/v1')

// 记录页面是否正在卸载/刷新
let isPageUnloading = false
if (typeof window !== 'undefined') {
  window.addEventListener('beforeunload', () => {
    isPageUnloading = true
  })
}

class ApiClient {
  private instance: AxiosInstance

  constructor() {
    this.instance = axios.create({
      baseURL: API_BASE_URL,
      timeout: 30000,
      headers: {
        'Content-Type': 'application/json',
      },
    })

    // 请求拦截器：自动带上 X-API-Key（契约 3.6）
    this.instance.interceptors.request.use(
      (config) => {
        const key = getApiKey()
        if (key && config.headers) {
          config.headers.set('X-API-Key', key)
        }
        return config
      },
      (error) => Promise.reject(error)
    )

    // 响应拦截器
    this.instance.interceptors.response.use(
      (response) => response,
      (error) => {
        // 如果页面正在卸载、请求被浏览器取消 (ERR_CANCELED)、或者是主动取消，不弹出报错 toast
        if (isPageUnloading || axios.isCancel(error) || error.code === 'ERR_CANCELED') {
          return Promise.reject(error)
        }

        // 如果静默请求标记为 true（例如后台硬件轮询），不触发全局错误提示
        if (error.config?.silent) {
          return Promise.reject(error)
        }

        // 鉴权失败：提示补齐 API Key 并弹出配置框（系统健康检查接口除外）
        const status = error.response?.status
        if (status === 401 || status === 403) {
          ElMessage.warning({
            message: 'API Key 未配置或无效，请在右上角「API Key」中填写后重试',
            grouping: true,
          })
          promptApiKey()
          return Promise.reject(error)
        }

        const message = error.response?.data?.detail || error.message || '请求失败'

        // 屏蔽切页或刷新造成的网络中断弹窗
        if (message !== 'Network Error' && message !== 'canceled') {
          ElMessage.error({
            message,
            grouping: true,
          })
        }

        return Promise.reject(error)
      }
    )
  }

  public get<T = any>(url: string, config?: AxiosRequestConfig & { silent?: boolean }): Promise<AxiosResponse<T>> {
    return this.instance.get<T>(url, config)
  }

  public post<T = any>(url: string, data?: any, config?: AxiosRequestConfig & { silent?: boolean }): Promise<AxiosResponse<T>> {
    return this.instance.post<T>(url, data, config)
  }

  public put<T = any>(url: string, data?: any, config?: AxiosRequestConfig & { silent?: boolean }): Promise<AxiosResponse<T>> {
    return this.instance.put<T>(url, data, config)
  }

  public patch<T = any>(url: string, data?: any, config?: AxiosRequestConfig & { silent?: boolean }): Promise<AxiosResponse<T>> {
    return this.instance.patch<T>(url, data, config)
  }

  public delete<T = any>(url: string, config?: AxiosRequestConfig & { silent?: boolean }): Promise<AxiosResponse<T>> {
    return this.instance.delete<T>(url, config)
  }

  /**
   * 下载二进制内容（导出接口用）。返回 blob 与服务端给出的文件名。
   */
  public async download(
    url: string,
    config?: AxiosRequestConfig & { silent?: boolean }
  ): Promise<{ blob: Blob; filename: string }> {
    const response = await this.instance.get(url, { ...config, responseType: 'blob' })
    const blob = response.data as Blob
    const disposition = String(response.headers?.['content-disposition'] || '')
    const matched = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition)
    const filename = matched ? decodeURIComponent(matched[1]) : ''
    return { blob, filename }
  }
}

export const api = new ApiClient()

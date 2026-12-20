<template>
  <el-dialog
    v-model="visible"
    title="API Key 配置"
    width="520px"
    :close-on-click-modal="false"
    @open="onOpen"
  >
    <el-alert
      type="info"
      :closable="false"
      show-icon
      class="mb-16"
      title="控制面后端启用了 X-API-Key 鉴权"
      description="密钥来自后端环境变量 WQBENCH_API_KEY。填写后保存在本机浏览器（localStorage），之后所有接口请求都会自动带上该请求头。"
    />

    <el-form label-width="92px" size="default" @submit.prevent>
      <el-form-item label="API Key">
        <el-input
          v-model="draft"
          type="password"
          show-password
          clearable
          placeholder="请输入 WQBENCH_API_KEY 的值"
          @keyup.enter="save"
        />
      </el-form-item>
      <el-form-item label="当前状态">
        <el-tag :type="apiKeyConfigured ? 'success' : 'warning'" size="small" effect="plain">
          {{ apiKeyConfigured ? '已配置' : '未配置（所有需要鉴权的接口会被拒绝）' }}
        </el-tag>
      </el-form-item>
    </el-form>

    <template #footer>
      <el-button @click="clear">清除密钥</el-button>
      <el-button @click="visible = false">取消</el-button>
      <el-button type="primary" @click="save">保存</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  apiKeyConfigured,
  authDialogVisible,
  clearApiKey,
  getApiKey,
  setApiKey,
} from '@/api/auth'

const visible = computed({
  get: () => authDialogVisible.value,
  set: (value: boolean) => { authDialogVisible.value = value }
})

const draft = ref('')

function onOpen() {
  draft.value = getApiKey()
}

function save() {
  const value = draft.value.trim()
  if (!value) {
    ElMessage.warning('API Key 不能为空')
    return
  }
  setApiKey(value)
  ElMessage.success('API Key 已保存，后续请求会自动携带 X-API-Key')
  visible.value = false
}

function clear() {
  clearApiKey()
  draft.value = ''
  ElMessage.info('已清除本机保存的 API Key')
}
</script>

<style scoped lang="scss">
.mb-16 { margin-bottom: 16px; }
</style>

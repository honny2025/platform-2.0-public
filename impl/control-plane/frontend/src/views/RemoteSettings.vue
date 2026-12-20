<template>
  <div class="remote-settings-page">
    <el-card shadow="never" class="redirect-card">
      <el-result icon="warning" title="该配置页已被「评测目标」取代" sub-title="旧版是单目标扁平配置（SSH/HTTP 二选一），现改为多目标模型：手机集群 / OpenAI 兼容端点。">
        <template #extra>
          <el-button type="primary" @click="goTargets">前往评测目标</el-button>
        </template>
      </el-result>
      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="正在自动跳转"
        description="稍候将自动跳转到「评测目标」页面。"
      />
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { onMounted } from 'vue'
import { useRouter } from 'vue-router'

const router = useRouter()

const goTargets = () => router.replace('/targets')

onMounted(() => {
  // 兼容入口：旧链接自动跳转到新的多目标页面
  window.setTimeout(goTargets, 1200)
})
</script>

<style scoped lang="scss">
.remote-settings-page {
  max-width: 860px;
  margin: 0 auto;

  .redirect-card {
    border-radius: 12px;
  }
}
</style>

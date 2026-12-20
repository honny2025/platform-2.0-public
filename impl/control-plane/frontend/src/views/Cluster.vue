<template>
  <section class="cluster-view">
    <el-tabs v-model="mode">
      <el-tab-pane label="模拟节点" name="demo" />
      <el-tab-pane label="真实集群" name="live" />
    </el-tabs>
    <template v-if="mode === 'demo'">
      <header><h2>部署演练</h2><el-tag type="warning">模拟环境 · 不执行推理</el-tag>
        <el-button @click="reset">重置演练</el-button></header>
      <div class="picker"><label>候选模型 <select v-model.number="selected">
        <option v-for="(m,i) in models" :key="m.name" :value="i">{{ m.name }}</option>
      </select></label><span>预计占用 <b>{{ required(models[selected]) }} MiB</b> · 含 256 MiB 模拟余量</span></div>
      <el-table :data="nodes">
        <el-table-column prop="name" label="模拟节点" min-width="115" />
        <el-table-column label="模拟预算 · 已用 / 总量" min-width="175">
          <template #default="{row}">
            <div class="amount">{{ row.online ? used(row.service) : '—' }} / {{ row.budget }} MiB</div>
            <div class="track"><div :style="{width: (100 * used(row.service) / row.budget) + '%'}"></div></div>
          </template>
        </el-table-column>
        <el-table-column label="状态" min-width="200"><template #default="{row}"><span :class="{running:row.service, muted:!row.online}">{{ row.service || (row.online ? '空闲' : '离线') }}</span></template></el-table-column>
        <el-table-column label="操作" width="125"><template #default="{row}">
          <el-button size="small" @click="act(row.name)">{{ row.service ? '停止服务' : '模拟部署' }}</el-button>
        </template></el-table-column>
      </el-table>
      <p role="status">{{ feedback }}</p>
    </template>
    <template v-else>
    <header>
      <h2>节点与服务</h2>
      <el-tag :type="online ? 'success' : 'info'">{{ checking ? '连接中' : online ? '服务在线' : '未连接' }}</el-tag>
      <el-button :loading="checking" @click="refresh">重新连接</el-button>
    </header>
    <iframe v-if="online" :src="origin" title="手机集群控制台" />
    <el-result v-else-if="!checking" icon="info" title="手机集群未连接" :sub-title="`设备服务地址：${origin}`" />
    </template>
  </section>
</template>
<script setup lang="ts">
import { ref, watch } from 'vue'
const mode = ref('demo')
const models = [{name:'Qwen2.5 0.5B Q4_K_M', bytes:491400032},{name:'Qwen2.5 1.5B Q4_K_M', bytes:1117320736}]
function required(model: {bytes: number}) { return Math.ceil(model.bytes / 1048576) + 256 }
function used(service: string) {
  const model = models.find(m => m.name === service)
  return model ? required(model) : 0
}
const initial = () => [1536,768,2048].map((budget,i)=>({name:`SIM-0${i+1}`,budget,online:i!==2,service:''}))
const nodes = ref(initial())
const selected = ref(0)
const feedback = ref('')
function reset(){nodes.value=initial(); selected.value=0; feedback.value='演练已重置'}
function act(name: string){
  const row = nodes.value.find(node => node.name === name)
  if (!row) return
  const model=models[selected.value]
  const need=required(model)
  if(row.service){row.service='';feedback.value=`${row.name}：模拟服务已停止`}
  else if(!row.online){feedback.value=`${row.name}：节点离线，未部署`}
  else if(need>row.budget){feedback.value=`${row.name}：预算不足，需要 ${need} MiB，可用 ${row.budget} MiB`}
  else {row.service=model.name;feedback.value=`${row.name}：模拟部署成功，剩余预算 ${row.budget-need} MiB`}
}
const origin = `http://${window.location.hostname}:8000`
const checking = ref(false)
const online = ref(false)
async function refresh() {
  checking.value = true
  try {
    const response = await fetch('/cluster-health', { cache: 'no-store', signal: AbortSignal.timeout(4000) })
    online.value = response.ok && response.headers.get('content-type')?.includes('application/json') === true
  } catch {
    online.value = false
  } finally {
    checking.value = false
  }
}
watch(mode, value => { if(value==='live') void refresh() })
</script>
<style scoped>
.cluster-view header {display:flex;align-items:center;gap:12px;flex-wrap:wrap;border-bottom:1px solid #26344a;padding-bottom:12px}
.cluster-view h2 {margin:0 auto 0 0;font-size:18px}
iframe {display:block;width:100%;height:72vh;border:0}

.picker, p[role=status]:not(:empty) {background:#121e31;color:#adbed5;padding:16px 18px;border-radius:10px;margin:18px 0}
.picker {display:flex;align-items:center;gap:18px;flex-wrap:wrap}
select {background:#0a1422;color:#edf6ff;margin-left:10px;padding:9px;border:1px solid #385372;border-radius:6px}
.picker b,.running {color:#59e4cf}
.muted {color:#96a8c0}
.track {height:5px;border-radius:6px;background:#2a3a52;max-width:180px;margin:5px 0}
.track div {height:100%;background:linear-gradient(90deg,#5f95ff,#32daca);border-radius:inherit}
.amount {font-variant-numeric:tabular-nums}
.cluster-view :deep(.el-table__row td) {padding:16px 0}
p[role=status]:not(:empty) {border-left:3px solid #5eb6ff}
</style>

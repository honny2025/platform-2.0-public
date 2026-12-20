<template>
  <el-config-provider :locale="zhCn">
    <router-view />
  </el-config-provider>
</template>

<script setup lang="ts">
import zhCn from 'element-plus/es/locale/lang/zh-cn'
</script>

<style>
@import url('https://fonts.googleapis.com/css2?family=Fira+Code:wght@400;500;600&family=Inter:wght@400;500;600;700;800&display=swap');

:root {
  --bg-dark: #0a0e17;
  --bg-card: #111827;
  --bg-surface: #1e293b;
  --border-color: rgba(255, 255, 255, 0.08);
  --text-main: #f8fafc;
  --text-muted: #94a3b8;
  --accent-cyan: #06b6d4;
  --accent-blue: #3b82f6;
  --accent-emerald: #10b981;
  --accent-amber: #f59e0b;
  --accent-rose: #f43f5e;
  --accent-purple: #8b5cf6;
}

body {
  margin: 0;
  padding: 0;
  background-color: var(--bg-dark);
  color: var(--text-main);
  font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
  -webkit-font-smoothing: antialiased;
}

code, pre, .font-mono {
  font-family: 'Fira Code', monospace;
}

/* Override Element Plus Dark Mode Aesthetics */
.el-card {
  background-color: var(--bg-card) !important;
  border: 1px solid var(--border-color) !important;
  color: var(--text-main) !important;
  border-radius: 12px !important;
}

.el-card__header {
  border-bottom: 1px solid var(--border-color) !important;
}

.el-table {
  background-color: transparent !important;
  color: var(--text-main) !important;
}

.el-table tr, .el-table th.el-table__cell {
  background-color: var(--bg-card) !important;
  color: var(--text-main) !important;
  border-bottom: 1px solid var(--border-color) !important;
}

.el-table--striped .el-table__body tr.el-table__row--striped td.el-table__cell {
  background-color: rgba(255, 255, 255, 0.02) !important;
}

.el-table__inner-wrapper::before {
  background-color: var(--border-color) !important;
}

.el-dialog {
  background-color: var(--bg-card) !important;
  border: 1px solid var(--border-color) !important;
  border-radius: 16px !important;
}

.el-dialog__title {
  color: var(--text-main) !important;
  font-weight: 700 !important;
}

.el-input__wrapper, .el-textarea__inner, .el-select__wrapper {
  background-color: var(--bg-surface) !important;
  box-shadow: 0 0 0 1px var(--border-color) inset !important;
  color: var(--text-main) !important;
  border-radius: 8px !important;
}

.el-input__inner {
  color: var(--text-main) !important;
}

.el-descriptions {
  --el-descriptions-table-border: 1px solid var(--border-color);
  --el-descriptions-item-bordered-label-background: var(--bg-surface);
}

.el-descriptions__cell {
  background-color: var(--bg-card) !important;
  color: var(--text-main) !important;
}

.el-tabs--border-card {
  background-color: var(--bg-card) !important;
  border: 1px solid var(--border-color) !important;
}

.el-tabs--border-card > .el-tabs__header {
  background-color: var(--bg-surface) !important;
  border-bottom: 1px solid var(--border-color) !important;
}

.el-tabs--border-card > .el-tabs__header .el-tabs__item.is-active {
  background-color: var(--bg-card) !important;
  color: var(--accent-cyan) !important;
  border-right-color: var(--border-color) !important;
  border-left-color: var(--border-color) !important;
}

.el-tabs--border-card > .el-tabs__header .el-tabs__item {
  color: var(--text-muted) !important;
}

.el-tag {
  border-radius: 6px !important;
  font-weight: 600 !important;
}

.el-button--primary {
  background: linear-gradient(135deg, var(--accent-cyan), var(--accent-blue)) !important;
  border: none !important;
  font-weight: 600 !important;
  border-radius: 8px !important;
}

.el-button--primary:hover {
  opacity: 0.9;
}
</style>

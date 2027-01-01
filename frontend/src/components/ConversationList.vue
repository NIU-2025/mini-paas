<script setup>
defineProps({
  conversations: { type: Array, required: true },
  selectedId: [String, Number],
  disabled: Boolean,
})
defineEmits(['create', 'select', 'rename', 'remove'])
</script>

<template>
  <div class="conversations">
    <div v-if="$slots.tools" class="sidebar-tools"><slot name="tools" /></div>
    <div class="history-heading"><div><strong>会话</strong><small>选择或管理历史对话</small></div><span>{{ conversations.length }}</span></div>
    <el-button type="primary" :disabled="disabled" @click="$emit('create')">新建对话</el-button>
    <div class="conversation-list">
      <p v-if="!conversations.length" class="empty-hint">暂无历史对话</p>
      <div v-for="item in conversations" :key="item.id" class="conversation" :class="{ selected: selectedId === item.id }">
        <button class="conversation-title" :disabled="disabled" :title="item.title"
                :aria-current="selectedId === item.id" @click="$emit('select', item)">
          {{ item.title }}
        </button>
        <el-dropdown trigger="click" :disabled="disabled">
          <button class="more" :disabled="disabled" aria-label="对话操作">⋯</button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item @click="$emit('rename', item)">重命名</el-dropdown-item>
              <el-dropdown-item @click="$emit('remove', item)">删除</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </div>
  </div>
</template>

<style scoped>
.conversations {
  display: flex;
  flex-direction: column;
  gap: var(--panel-gap);
  height: 100%;
  min-height: 0;
}
.conversations > .el-button { flex: none; height: 36px; }
.sidebar-tools {
  flex: none;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border);
}
.sidebar-tools :deep(.el-button) {
  height: 28px;
  min-height: 28px;
  padding: 0 9px;
  border-radius: var(--radius-sm);
  border-color: var(--border);
  background: var(--surface-muted);
  color: var(--text-secondary);
  box-shadow: none;
  font-size: 12px;
  font-weight: 600;
  transition: background-color .16s ease, color .16s ease, border-color .16s ease;
}
.sidebar-tools :deep(.el-button):hover {
  transform: none;
  border-color: var(--el-color-primary-light-7);
  background: var(--primary-soft);
  color: var(--primary);
  box-shadow: none;
}
.history-heading { display: flex; align-items: center; justify-content: space-between; padding: 3px 2px; }
.history-heading strong, .history-heading small { display: block; }
.history-heading strong { font-size: 15px; color: var(--text-primary); }
.history-heading small { margin-top: 5px; font-size: 12px; color: var(--text-secondary); }
.history-heading > span { padding: 3px 8px; border-radius: 8px; color: var(--text-secondary); background: var(--surface-muted); font-size: 12px; }
.conversation-list { overflow-y: auto; overscroll-behavior: contain; }
.empty-hint { font-size: 13px; padding: 12px; }
.conversation {
  display: flex;
  align-items: center;
  border-radius: var(--el-border-radius-base);
  margin-bottom: 4px;
}
.conversation:hover { background: var(--surface-muted); }
.conversation.selected { color: var(--primary); background: var(--primary-soft); font-weight: 600; }
:is(.conversation-title, .more) {
  border: 0;
  background: none;
  cursor: pointer;
  color: inherit;
  font: inherit;
}
.conversation button:disabled { cursor: default; }
.conversation button:focus-visible { outline-offset: -2px; }
.conversation-title {
  flex: 1;
  min-width: 0;
  text-align: left;
  padding: 11px 0 11px 12px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.more { padding: 8px 10px; color: var(--text-secondary); font-size: 18px; }
.more:hover { color: var(--primary); }
</style>

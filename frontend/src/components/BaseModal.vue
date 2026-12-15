<script setup>
import { nextTick, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'

const props = defineProps({
  open: Boolean,
  title: { type: String, required: true },
  description: { type: String, default: '' },
  wide: Boolean,
  busy: Boolean
})
const emit = defineEmits(['close'])
const dialog = ref(null)

watch(() => props.open, async value => {
  await nextTick()
  if (value && !dialog.value?.open) dialog.value?.showModal()
  if (!value && dialog.value?.open) dialog.value.close()
})

function close() {
  if (!props.busy) emit('close')
}
</script>

<template>
  <Teleport to="body">
    <dialog ref="dialog" class="modal" :class="{ 'modal-wide': wide }" @cancel.prevent="close" @click.self="close">
      <div class="modal-header">
        <div>
          <span class="eyebrow">MINNAN TILE ARCHIVE</span>
          <h2>{{ title }}</h2>
          <p v-if="description" class="text-soft">{{ description }}</p>
        </div>
        <button class="icon-button" type="button" aria-label="关闭对话框" :disabled="busy" @click="close">
          <AppIcon name="close" />
        </button>
      </div>
      <div class="modal-body">
        <slot />
      </div>
      <div v-if="$slots.footer" class="modal-footer">
        <slot name="footer" />
      </div>
    </dialog>
  </Teleport>
</template>
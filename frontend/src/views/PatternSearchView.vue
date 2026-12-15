<script setup>
import { reactive, ref } from 'vue'
import { searchApi } from '../api/resources.js'
import AppIcon from '../components/AppIcon.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import LoadingState from '../components/LoadingState.vue'
import PageHeader from '../components/PageHeader.vue'

const form = reactive({ query: '', top_k: 8 })
const busy = ref(false)
const error = ref(null)
const result = ref(null)
const examples = ['回纹', '大象', '绿色万字几何对称', '莲花', '对称几何', '红砖花']

async function submit() {
  const query = form.query.trim()
  if (!query || busy.value) return
  busy.value = true
  error.value = null
  try {
    const response = await searchApi.text({ query, top_k: form.top_k })
    result.value = response.data ?? response
  } catch (reason) {
    error.value = reason
    result.value = null
  } finally {
    busy.value = false
  }
}

function useExample(text) {
  form.query = text
  submit()
}

function swatchOf(item) {
  return Array.isArray(item.swatch) ? item.swatch : []
}

function tagsOf(item) {
  return Array.isArray(item.tags) ? item.tags : []
}
</script>

<template>
  <div class="stack search-view">
    <PageHeader
      eyebrow="ATTRIBUTE SEARCH"
      title="图文属性检索"
      description="按配色、题材与结构属性检索已入库纹样；结果用于人工筛选，不是识别概率，也不代表泛化准确率。"
    />

    <form class="filter-bar" @submit.prevent="submit">
      <div class="field search-field">
        <label for="pattern-query">检索描述</label>
        <input
          id="pattern-query"
          v-model="form.query"
          class="input"
          type="search"
          placeholder="例如：绿色万字几何对称 / 大象 / 回纹"
          autocomplete="off"
        />
      </div>
      <div class="field">
        <label for="pattern-top-k">返回数量</label>
        <select id="pattern-top-k" v-model.number="form.top_k" class="select">
          <option :value="5">前 5 个</option>
          <option :value="8">前 8 个</option>
          <option :value="12">前 12 个</option>
          <option :value="20">前 20 个</option>
        </select>
      </div>
      <button class="button button-primary" type="submit" :disabled="busy || !form.query.trim()">
        <AppIcon name="search" :size="16" />{{ busy ? '正在检索' : '检索纹样' }}
      </button>
    </form>

    <div class="example-row">
      <span class="example-label">示例</span>
      <button v-for="example in examples" :key="example" class="example-chip" type="button" :disabled="busy" @click="useExample(example)">{{ example }}</button>
    </div>

    <ErrorNotice :error="error" title="检索未完成" retryable @retry="submit" />
    <LoadingState v-if="busy" label="正在匹配配色、题材与结构属性" />

    <template v-else-if="result">
      <div v-if="result.note" class="notice notice-info search-note">
        <AppIcon name="warning" :size="16" />
        <p>{{ result.note }}</p>
      </div>

      <section class="panel">
        <div class="panel-header">
          <div>
            <h2 class="panel-title"><AppIcon name="search" :size="18" />检索结果</h2>
            <p>按属性覆盖率打分排序；同款不同配色会分别列出。</p>
          </div>
          <span class="tag">{{ result.n_matched ?? result.results?.length ?? 0 }} 款符合</span>
        </div>
        <EmptyState v-if="!result.results?.length" icon="search" title="没有匹配的纹样" description="尝试改用配色名（绿、红、蓝）、题材名或布局词（对称、几何、回纹）。" />
        <div v-else class="search-results">
          <article v-for="item in result.results" :key="item.code" class="search-card">
            <div class="search-thumb">
              <img v-if="item.thumb_url" :src="item.thumb_url" :alt="`${item.name || item.code} 参考图`" loading="lazy" />
              <span v-else class="thumb-placeholder"><AppIcon name="patterns" :size="20" /></span>
            </div>
            <div class="search-card-main">
              <div class="search-card-head">
                <div>
                  <strong>{{ item.name || item.code }}</strong>
                  <span class="mono search-code">{{ item.code }}</span>
                </div>
                <span class="tag score-tag">score {{ item.score }}</span>
              </div>
              <div v-if="swatchOf(item).length" class="search-colors">
                <span class="color-label">配色</span>
                <span v-for="(color, index) in swatchOf(item)" :key="`${color}-${index}`" class="color-dot" :style="{ background: color }" :title="color" />
                <span class="color-names">{{ (item.colors || []).join(' · ') }}</span>
              </div>
              <p v-if="item.reason" class="search-reason">{{ item.reason }}</p>
              <div v-if="tagsOf(item).length" class="sample-chips">
                <span v-for="tag in tagsOf(item)" :key="tag" class="sample-chip">{{ tag }}</span>
              </div>
            </div>
            <a v-if="item.thumb_url" class="search-link" :href="item.thumb_url" target="_blank" rel="noopener">查看参考图</a>
          </article>
        </div>
      </section>
    </template>

    <EmptyState v-else icon="search" title="输入描述开始检索" description="属性表覆盖本库已导入的「款|色」；同一款的不同配色会分别匹配。" />
  </div>
</template>

<style scoped>
.search-field { flex: 1 1 320px; }
.example-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.example-label { color: var(--muted); font-size: 9px; letter-spacing: .08em; }
.example-chip { padding: 3px 10px; border: 1px solid var(--line); border-radius: 999px; background: transparent; color: var(--text-soft); font-size: 10px; cursor: pointer; }
.example-chip:hover:not(:disabled) { border-color: var(--indigo-strong); color: var(--indigo); }
.example-chip:disabled { opacity: .5; cursor: default; }
.search-note { font-size: 10px; }
.search-results { display: flex; flex-direction: column; gap: 9px; padding: 14px; }
.search-card { display: flex; align-items: flex-start; gap: 13px; padding: 13px; border: 1px solid var(--line); border-radius: 9px; background: rgba(11, 16, 25, .7); }
.search-thumb { width: 64px; height: 64px; flex: 0 0 auto; overflow: hidden; border: 1px solid var(--line); border-radius: 7px; background: #0a0f17; }
.search-thumb img { width: 100%; height: 100%; object-fit: cover; }
.thumb-placeholder { display: flex; width: 100%; height: 100%; align-items: center; justify-content: center; color: var(--muted); }
.search-card-main { display: flex; min-width: 0; flex: 1; flex-direction: column; gap: 7px; }
.search-card-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; }
.search-card-head > div { display: flex; min-width: 0; flex-direction: column; gap: 4px; }
.search-card-head strong { font-size: 13px; font-weight: 580; }
.search-code { color: var(--muted); font-size: 9px; }
.score-tag { color: var(--indigo); }
.search-colors { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 10px; }
.search-colors .color-label { color: var(--muted); font-size: 8px; letter-spacing: .08em; }
.search-colors .color-dot { width: 12px; height: 12px; border: 1px solid rgba(255, 255, 255, .18); border-radius: 50%; }
.search-colors .color-names { color: var(--text-soft); }
.search-reason { margin: 0; color: var(--text-soft); font-size: 11px; line-height: 1.55; }
.search-link { flex: 0 0 auto; align-self: center; color: var(--indigo); font-size: 9px; text-decoration: none; }
@media (max-width: 520px) { .search-card { flex-wrap: wrap; } .search-link { width: 100%; text-align: right; } }
</style>
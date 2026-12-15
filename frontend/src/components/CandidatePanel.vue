<script setup>
import { computed } from 'vue'
import { formatNumber } from '../utils/format.js'
import { referenceFromCandidate, patternSamplesOf, sampleSiteSummary, sampleSiteNameOf } from '../utils/review.js'
import AppIcon from './AppIcon.vue'
import EmptyState from './EmptyState.vue'

const props = defineProps({
  candidates: { type: Array, default: () => [] },
  model: { type: Object, default: () => ({}) },
  quality: { type: Object, default: () => ({}) },
  warnings: { type: Array, default: () => [] },
  decision: { type: Object, default: () => ({}) },
  selectable: Boolean,
  selectedId: { type: String, default: '' }
})
const emit = defineEmits(['select'])
const ordered = computed(() => [...props.candidates].sort((a, b) => (a.rank ?? 999) - (b.rank ?? 999)))
const hasAccepted = computed(() => ordered.value.some(c => c.gate_passed === true))

const qualityEntries = computed(() => Object.entries(props.quality ?? {}).filter(([, value]) => ['string', 'number', 'boolean'].includes(typeof value)))
const origin = computed(() => props.model?.data_origin ?? props.model?.origin ?? '')
const decisionLevel = computed(() => props.decision?.level ?? '')
const decisionLabel = computed(() => ({ match: '命中纹样', candidate: '候选项', novel: '新纹样' })[decisionLevel.value] ?? '')
const colorway = computed(() => props.decision?.colorway ?? null)
const colorwayLabel = computed(() => ({ single: '库内单配色', same: '倾向某一配色', uncertain: '配色待确认' })[colorway.value?.status] ?? '')
const showList = computed(() => hasAccepted.value || (decisionLevel.value === 'candidate' && ordered.value.length > 0))

function referenceOf(candidate) {
  return referenceFromCandidate(candidate)
}
function colorsOf(candidate) {
  return Array.isArray(candidate.colors) ? candidate.colors : []
}
function swatchOf(candidate) {
  return Array.isArray(candidate.swatch) ? candidate.swatch : []
}
function samplesOf(candidate) {
  return patternSamplesOf(candidate)
}
function siteGroups(candidate) {
  return sampleSiteSummary(patternSamplesOf(candidate))
}
function siteOf(sample) {
  return sampleSiteNameOf(sample)
}
</script>

<template>
  <div class="candidate-panel">
    <div class="candidate-meta">
      <div><span>模型版本</span><strong class="mono">{{ model?.model_version ?? model?.version ?? model?.model_id ?? '—' }}</strong></div>
      <div><span>配置版本</span><strong class="mono">{{ model?.config_version ?? model?.config_id ?? '—' }}</strong></div>
      <div><span>阈值版本</span><strong class="mono">{{ model?.threshold_version ?? ordered[0]?.threshold_version ?? '—' }}</strong></div>
      <div><span>数据来源</span><strong>{{ origin || '—' }}</strong></div>
    </div>
    <div v-if="origin === 'synthetic'" class="notice notice-warning candidate-warning"><AppIcon name="warning" :size="16" /><p><strong>SYNTHETIC_ONLY</strong> · 合成模型，不代表真实效果</p></div>
    <div v-for="(warning, index) in warnings" :key="index" class="notice notice-warning candidate-warning"><AppIcon name="warning" :size="16" /><p>{{ warning.code }} · {{ warning.message }}</p></div>
    <div v-if="decisionLabel" class="candidate-decision" :class="`decision-${decisionLevel}`">
      <span class="decision-badge">{{ decisionLabel }}</span>
      <div class="decision-copy">
        <p>{{ decision.reason || '暂无判定理由' }}</p>
        <p v-if="colorway" class="decision-colorway"><strong>{{ colorwayLabel }}</strong> · {{ colorway.note }}</p>
      </div>
    </div>
    <div v-if="showList" class="candidate-list">
      <article v-for="candidate in ordered" :key="candidate.candidate_id ?? candidate.pattern_id ?? candidate.rank" class="candidate-card" :class="{ 'candidate-selected': selectedId === candidate.pattern_id }">
        <div class="candidate-rank"><span>RANK</span><strong>{{ String(candidate.rank ?? '—').padStart(2, '0') }}</strong></div>
        <div class="candidate-main">
          <div class="candidate-name"><div><strong>{{ candidate.name ?? candidate.pattern_name ?? '未命名图案' }}</strong><span class="mono">{{ candidate.pattern_code ?? candidate.pattern_id }}</span></div><span v-if="candidate.gate_passed" class="tag">阈值建议通过</span></div>
          <div v-if="colorsOf(candidate).length" class="candidate-colors">
            <span class="reference-label">配色</span>
            <span v-for="(color, index) in swatchOf(candidate)" :key="`${color}-${index}`" class="color-dot" :style="{ background: color }" :title="color" />
            <span class="color-names">{{ colorsOf(candidate).join(' · ') }}</span>
          </div>
          <div v-if="referenceOf(candidate)" class="candidate-reference">
            <img v-if="referenceOf(candidate).imageUrl" class="reference-thumb" :src="referenceOf(candidate).imageUrl" :alt="`${referenceOf(candidate).patternName || candidate.name || '候选'} 参考图`" loading="lazy" />
            <span class="reference-label">参考样本</span>
            <span class="mono">{{ referenceOf(candidate).archiveNo || '—' }}</span>
            <span class="reference-site">{{ referenceOf(candidate).siteName || '未标注地点' }}</span>
            <a v-if="referenceOf(candidate).imageUrl" :href="referenceOf(candidate).imageUrl" target="_blank" rel="noopener">查看参考图</a>
          </div>
          <div class="candidate-scores">
            <div><span>Weighted Mahalanobis Distance</span><strong class="mono">{{ formatNumber(candidate.distance) }}</strong></div>
            <div><span>距离平方 d²</span><strong class="mono">{{ formatNumber(candidate.distance_squared) }}</strong></div>
            <div><span>候选 margin</span><strong class="mono">{{ candidate.margin == null ? '—' : formatNumber(candidate.margin) }}</strong></div>
            <div><span>相似度分数 <small>非概率</small></span><strong class="mono">{{ formatNumber(candidate.similarity_score) }}</strong></div>
          </div>
          <div v-if="samplesOf(candidate).length" class="pattern-samples">
            <div class="pattern-samples-head"><span>该款库内样本</span><span class="mono">{{ samplesOf(candidate).length }} 张</span></div>
            <div class="sample-chips"><span v-for="group in siteGroups(candidate)" :key="group.name" class="sample-chip">{{ group.name }} ×{{ group.count }}</span></div>
            <details class="sample-details">
              <summary>展开样本清单</summary>
              <ul class="sample-list">
                <li v-for="sample in samplesOf(candidate)" :key="sample.sample_id ?? sample.asset_id">
                  <span class="mono">{{ sample.archive_no || '—' }}</span>
                  <span class="sample-site">{{ siteOf(sample) }}</span>
                  <span class="mono sample-distance">{{ sample.distance == null ? '距离 —' : `d ${formatNumber(sample.distance)}` }}</span>
                  <a v-if="sample.image_url" :href="sample.image_url" target="_blank" rel="noopener">看原图</a>
                </li>
              </ul>
            </details>
          </div>
          <div class="candidate-foot"><span>score_semantics: {{ candidate.score_semantics ?? 'non_probability' }}</span><span>gate_passed 不等于最终确认</span></div>
          <details v-if="candidate.evidence" class="candidate-evidence"><summary>查看质量与特征证据</summary><pre class="code-block">{{ JSON.stringify(candidate.evidence, null, 2) }}</pre></details>
        </div>
        <button v-if="selectable" class="button button-small" :class="selectedId === candidate.pattern_id ? 'button-primary' : 'button-secondary'" type="button" @click="emit('select', candidate)">{{ selectedId === candidate.pattern_id ? '已选择' : '选择类别' }}</button>
      </article>
    </div>
    <EmptyState v-else-if="decisionLevel === 'candidate'" icon="search" title="候选项待人工确认" description="Top-1 未通过阈值，但仍在候补边界内；若无候选卡片请结合原图判断。" />
    <EmptyState v-else icon="search" :title="decisionLevel === 'novel' ? '数据库无收录' : '暂无候选'" :description="decisionLevel === 'novel' ? '可能是全新花砖或者输入错误' : '当前 attempt 没有返回候选记录'" />
    <details class="quality-details" open>
      <summary>识别质量依据</summary>
      <dl v-if="qualityEntries.length" class="quality-grid"><div v-for="([key, value]) in qualityEntries" :key="key"><dt>{{ key }}</dt><dd>{{ typeof value === 'number' ? formatNumber(value) : value }}</dd></div></dl>
      <p v-else class="muted">当前 attempt 未返回结构化质量字段。</p>
      <pre v-if="Object.keys(quality ?? {}).some(key => !qualityEntries.some(([name]) => name === key))" class="code-block">{{ JSON.stringify(quality, null, 2) }}</pre>
    </details>
  </div>
</template>

<style scoped>
.candidate-panel { display: flex; flex-direction: column; gap: 14px; }
.candidate-meta { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; padding: 13px; border: 1px solid var(--line); border-radius: 8px; background: #0a0f17; }
.candidate-meta > div { display: flex; min-width: 0; flex-direction: column; gap: 5px; }
.candidate-meta span { color: var(--muted); font-size: 9px; }
.candidate-meta strong { overflow: hidden; color: var(--text-soft); font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.candidate-warning { padding: 10px 12px; font-size: 10px; }
.candidate-decision { display: flex; align-items: flex-start; gap: 11px; padding: 11px 13px; border: 1px solid var(--line); border-radius: 8px; background: #0a0f17; }
.candidate-decision .decision-badge { flex: 0 0 auto; padding: 4px 10px; border: 1px solid currentColor; border-radius: 999px; font-size: 10px; letter-spacing: .04em; }
.candidate-decision .decision-copy { display: flex; flex-direction: column; gap: 4px; }
.candidate-decision .decision-copy p { margin: 0; color: var(--text-soft); font-size: 11px; line-height: 1.5; }
.candidate-decision .decision-colorway { color: var(--muted); font-size: 10px; }
.decision-match { color: var(--green); border-color: rgba(74, 178, 128, .4); }
.decision-candidate { color: var(--clay); border-color: rgba(210, 138, 90, .4); }
.decision-novel { color: var(--indigo); border-color: rgba(120, 140, 255, .35); }
.candidate-colors { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 9px; color: var(--text-soft); font-size: 10px; }
.candidate-colors .reference-label { color: var(--muted); font-size: 8px; letter-spacing: .08em; }
.candidate-colors .color-dot { width: 12px; height: 12px; border: 1px solid rgba(255, 255, 255, .18); border-radius: 50%; }
.candidate-colors .color-names { color: var(--text-soft); }
.candidate-reference .reference-thumb { width: 42px; height: 42px; flex: 0 0 auto; border: 1px solid var(--line); border-radius: 6px; object-fit: cover; background: #0a0f17; }
.candidate-list { display: flex; flex-direction: column; gap: 9px; }
.candidate-card { display: flex; align-items: flex-start; gap: 13px; padding: 14px; border: 1px solid var(--line); border-radius: 9px; background: rgba(11, 16, 25, .7); transition: border-color 150ms, background 150ms; }
.candidate-selected { border-color: var(--indigo-strong); background: var(--indigo-dim); }
.candidate-rank { display: flex; width: 34px; flex: 0 0 auto; flex-direction: column; gap: 4px; color: var(--muted); }
.candidate-rank span { font-size: 7px; letter-spacing: .12em; }
.candidate-rank strong { color: var(--indigo); font-family: Consolas, monospace; font-size: 19px; font-weight: 500; }
.candidate-main { min-width: 0; flex: 1; }
.candidate-name { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; }
.candidate-name > div { display: flex; min-width: 0; flex-direction: column; gap: 4px; }
.candidate-name strong { font-size: 13px; font-weight: 580; }
.candidate-name .mono { color: var(--muted); font-size: 9px; overflow-wrap: anywhere; }
.candidate-name .tag { color: var(--green); }
.candidate-scores { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; margin-top: 13px; }
.candidate-scores > div { display: flex; flex-direction: column; gap: 4px; }
.candidate-scores span { color: var(--muted); font-size: 8px; }
.candidate-scores small { color: var(--clay); }
.candidate-scores strong { color: #c5d0e7; font-size: 11px; font-weight: 500; }
.candidate-reference { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 9px; padding: 7px 9px; border: 1px solid var(--line-soft); border-radius: 6px; background: #0a0f17; color: var(--text-soft); font-size: 10px; }
.candidate-reference .reference-label { color: var(--muted); font-size: 8px; letter-spacing: .08em; }
.candidate-reference .reference-site { color: var(--indigo); }
.candidate-reference a { margin-left: auto; color: var(--indigo); font-size: 9px; text-decoration: none; }
.pattern-samples { margin-top: 11px; padding: 8px 9px; border: 1px solid var(--line-soft); border-radius: 6px; background: rgba(10, 15, 23, .6); }
.pattern-samples-head { display: flex; justify-content: space-between; color: var(--muted); font-size: 8px; letter-spacing: .08em; }
.sample-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 7px; }
.sample-chip { padding: 3px 8px; border: 1px solid var(--line); border-radius: 999px; color: var(--text-soft); font-size: 9px; }
.sample-details { margin-top: 8px; color: var(--muted); font-size: 9px; }
.sample-details summary { cursor: pointer; }
.sample-list { display: flex; flex-direction: column; gap: 2px; margin: 7px 0 0; padding: 0; list-style: none; }
.sample-list li { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 5px 4px; border-top: 1px solid var(--line-soft); }
.sample-list li:first-child { border-top: none; }
.sample-list .sample-site { color: var(--text-soft); }
.sample-list .sample-distance { margin-left: auto; color: var(--muted); }
.sample-list a { color: var(--indigo); text-decoration: none; }
.candidate-foot { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 6px; margin-top: 12px; color: #59677e; font-size: 8px; }
.candidate-evidence { margin-top: 11px; color: var(--muted); font-size: 10px; }
.candidate-evidence summary,
.quality-details summary { cursor: pointer; }
.candidate-evidence pre { margin-top: 9px; }
.candidate-card > .button { flex: 0 0 auto; }
.quality-details { color: var(--text-soft); font-size: 11px; }
.quality-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; margin: 13px 0; }
.quality-grid > div { padding: 9px; border: 1px solid var(--line-soft); border-radius: 6px; }
.quality-grid dt { color: var(--muted); font-size: 8px; }
.quality-grid dd { margin: 5px 0 0; font-size: 10px; overflow-wrap: anywhere; }
@media (max-width: 520px) { .candidate-card { flex-wrap: wrap; } .candidate-scores { grid-template-columns: 1fr; } .candidate-card > .button { width: 100%; } }
</style>
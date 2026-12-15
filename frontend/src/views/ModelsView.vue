<script setup>
import { onMounted, reactive, ref } from 'vue'
import { modelsApi } from '../api/resources.js'
import { DEFAULT_PAGE_SIZE } from '../constants.js'
import { useUiStore } from '../stores/ui.js'
import { formatDate, listOf, shortId } from '../utils/format.js'
import { localError, notifySuccess, parseJsonObject, prettyJson as pretty, showError } from '../utils/apiFeedback.js'
import { entityFrom } from '../utils/entity.js'
import AppIcon from '../components/AppIcon.vue'
import PageHeader from '../components/PageHeader.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import StatusBadge from '../components/StatusBadge.vue'
import PaginationBar from '../components/PaginationBar.vue'
import EmptyState from '../components/EmptyState.vue'
import LoadingState from '../components/LoadingState.vue'
import BaseModal from '../components/BaseModal.vue'

const ui = useUiStore()
const models = ref([])
const page = ref(1)
const pageSize = ref(DEFAULT_PAGE_SIZE)
const total = ref(0)
const listBusy = ref(false)
const listError = ref(null)
const selectedId = ref('')
const selectedModel = ref(null)
const detailBusy = ref(false)
const detailError = ref(null)
const actionBusy = ref('')
const actionError = ref(null)
const modal = ref('')
const modalBusy = ref(false)
const modalError = ref(null)
const buildJson = ref('{}')
const importFiles = reactive({ manifest: null, npz: null })
const rollbackId = ref('')
const lastResult = ref(null)

const actionNames = {
  validate: '模型校验',
  publish: '模型发布',
  retire: '模型停用',
  rollback: '模型回滚'
}

function modelId(model) {
  return model?.model_id ?? model?.model_version_id ?? model?.id ?? model?.version_id ?? null
}


function originOf(model) {
  return model?.data_origin ?? model?.dataset?.data_origin ?? model?.dataset_manifest_json?.data_origin ?? model?.manifest?.data_origin ?? null
}

function syntheticWarning(model) {
  return model?.synthetic_warning ?? model?.manifest?.synthetic_warning ?? model?.dataset?.synthetic_warning ?? null
}

function isSynthetic(model) {
  return String(originOf(model) ?? '').toLowerCase() === 'synthetic' || model?.is_synthetic === true || Boolean(syntheticWarning(model))
}

function modelVersion(model) {
  return model?.version ?? model?.model_version ?? model?.name ?? shortId(modelId(model))
}


async function loadModels(notify = true) {
  listBusy.value = true
  listError.value = null
  try {
    const response = await modelsApi.list({ page: page.value, page_size: pageSize.value })
    const result = listOf(response)
    models.value = Array.isArray(result.items) ? result.items : []
    page.value = Number.isFinite(result.page) && result.page > 0 ? result.page : page.value
    pageSize.value = Number.isFinite(result.pageSize) && result.pageSize > 0 ? result.pageSize : pageSize.value
    total.value = Number.isFinite(result.total) ? result.total : models.value.length
    if (notify) notifySuccess(ui,'模型列表已更新', response)
    return true
  } catch (error) {
    showError(ui,error, listError)
    return false
  } finally {
    listBusy.value = false
  }
}

async function loadModel(id, notify = true) {
  if (!id) {
    showError(ui,localError('缺少模型 ID，无法读取详情', 'MODEL_ID_REQUIRED'), detailError)
    return null
  }
  detailBusy.value = true
  detailError.value = null
  try {
    const response = await modelsApi.get(id)
    selectedModel.value = entityFrom(response, ['model', 'model_version'])
    if (notify) notifySuccess(ui,'模型详情已加载', response)
    return selectedModel.value
  } catch (error) {
    showError(ui,error, detailError)
    return null
  } finally {
    detailBusy.value = false
  }
}

function openDetail(model) {
  selectedId.value = modelId(model) ?? ''
  selectedModel.value = null
  actionError.value = null
  modal.value = 'detail'
  loadModel(selectedId.value)
}

function openBuild() {
  modalError.value = null
  modal.value = 'build'
}

function openImport() {
  importFiles.manifest = null
  importFiles.npz = null
  modalError.value = null
  modal.value = 'import'
}

function openRollback() {
  rollbackId.value = ''
  modalError.value = null
  modal.value = 'rollback'
}

function closeModal() {
  if (modalBusy.value || detailBusy.value || actionBusy.value) return
  modal.value = ''
  modalError.value = null
}

function rememberResult(action, response) {
  lastResult.value = {
    action,
    model: entityFrom(response, ['model', 'model_version']),
    requestId: response?.requestId ?? null
  }
}

async function submitBuild() {
  modalError.value = null
  let body
  try {
    body = parseJsonObject(buildJson.value)
  } catch (error) {
    showError(ui,error, modalError)
    return
  }
  modalBusy.value = true
  try {
    const response = await modelsApi.build(body)
    rememberResult('模型构建请求已受理', response)
    notifySuccess(ui,'模型构建请求已受理', response)
    modal.value = ''
    await loadModels(false)
  } catch (error) {
    showError(ui,error, modalError)
  } finally {
    modalBusy.value = false
  }
}

async function submitImport() {
  modalError.value = null
  if (!importFiles.manifest || !importFiles.npz) {
    showError(ui,localError('请同时选择 manifest JSON 文件和 NPZ 模型包', 'MODEL_FILES_REQUIRED'), modalError)
    return
  }
  const form = new FormData()
  form.append('manifest', importFiles.manifest)
  form.append('npz', importFiles.npz)
  modalBusy.value = true
  try {
    const response = await modelsApi.import(form)
    rememberResult('模型导入请求已受理', response)
    notifySuccess(ui,'模型导入请求已受理', response)
    modal.value = ''
    await loadModels(false)
  } catch (error) {
    showError(ui,error, modalError)
  } finally {
    modalBusy.value = false
  }
}

async function runAction(action, model) {
  const id = modelId(model)
  if (!id || actionBusy.value) return
  actionError.value = null
  actionBusy.value = `${action}:${id}`
  try {
    const response = await modelsApi[action](id, {})
    rememberResult(`${actionNames[action]}接口调用成功`, response)
    notifySuccess(ui,`${actionNames[action]}接口调用成功`, response)
    await Promise.all([loadModels(false), loadModel(id, false)])
  } catch (error) {
    showError(ui,error, actionError)
  } finally {
    actionBusy.value = ''
  }
}

async function submitRollback() {
  modalError.value = null
  if (!rollbackId.value) {
    showError(ui,localError('请选择要恢复为当前版本的既有模型', 'MODEL_ID_REQUIRED'), modalError)
    return
  }
  modalBusy.value = true
  try {
    const response = await modelsApi.rollback({ model_id: rollbackId.value })
    rememberResult('模型回滚接口调用成功', response)
    notifySuccess(ui,'模型回滚接口调用成功', response)
    modal.value = ''
    await loadModels(false)
    if (selectedId.value === rollbackId.value) await loadModel(selectedId.value, false)
  } catch (error) {
    showError(ui,error, modalError)
  } finally {
    modalBusy.value = false
  }
}

function changePage(value) {
  if (listBusy.value || value < 1) return
  page.value = value
  loadModels()
}

onMounted(() => loadModels())
</script>

<template>
  <div class="stack">
    <PageHeader
      eyebrow="MODEL GOVERNANCE"
      title="模型版本"
      description="构建、导入、校验与发布均直接调用模型治理 API；版本状态、数据来源和冻结谱系以服务端返回为准。"
    >
      <template #actions>
        <button class="button button-secondary" type="button" :disabled="listBusy" @click="loadModels()">
          <AppIcon name="refresh" :size="17" />刷新
        </button>
        <button class="button button-secondary" type="button" :disabled="listBusy || modalBusy" @click="openRollback">
          <AppIcon name="undo" :size="17" />回滚
        </button>
        <button class="button button-clay" type="button" :disabled="modalBusy" @click="openImport">
          <AppIcon name="upload" :size="17" />导入模型
        </button>
        <button class="button button-primary" type="button" :disabled="modalBusy" @click="openBuild">
          <AppIcon name="plus" :size="17" />构建模型
        </button>
      </template>
    </PageHeader>

    <div class="origin-notice" role="note">
      <AppIcon name="warning" :size="23" />
      <div>
        <strong>SYNTHETIC_ONLY / 合成警告</strong>
        <p>标记为 synthetic 的模型只代表合成数据评估结果，不代表真实闽南花砖识别效果；真实效果不得由合成指标推断。</p>
      </div>
    </div>

    <section v-if="lastResult" class="result-receipt" aria-live="polite">
      <div class="receipt-heading">
        <AppIcon :name="isSynthetic(lastResult.model) ? 'warning' : 'check'" :size="20" />
        <strong>{{ lastResult.action }}</strong>
        <button class="icon-button receipt-close" type="button" aria-label="关闭操作回执" @click="lastResult = null">
          <AppIcon name="close" :size="17" />
        </button>
      </div>
      <div class="receipt-meta mono">
        <span>data_origin: {{ originOf(lastResult.model) ?? '未返回' }}</span>
        <span v-if="lastResult.requestId">request_id: {{ lastResult.requestId }}</span>
      </div>
      <p v-if="syntheticWarning(lastResult.model)" class="receipt-warning">{{ syntheticWarning(lastResult.model) }}</p>
      <p v-else-if="isSynthetic(lastResult.model)" class="receipt-warning">合成模型，不代表真实效果</p>
    </section>

    <ErrorNotice v-if="listError" :error="listError" title="模型列表未能载入" @retry="loadModels()" />
    <ErrorNotice v-if="actionError && modal !== 'detail'" :error="actionError" title="模型操作未完成" compact />

    <section class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title"><AppIcon name="models" :size="19" />版本清单</h2>
          <p>列表数据来自 GET /models，合成来源与当前默认版本单独标识。</p>
        </div>
        <span v-if="listBusy" class="cluster muted"><span class="spinner" />正在同步</span>
      </div>
      <LoadingState v-if="listBusy && !models.length" label="正在读取模型版本" />
      <EmptyState
        v-else-if="!models.length && !listError"
        icon="models"
        title="暂无模型版本"
        description="GET /models 当前未返回模型记录，可发起真实构建或导入 manifest 与 NPZ 包。"
      >
        <div class="button-row">
          <button class="button button-secondary" type="button" @click="openImport"><AppIcon name="upload" :size="17" />导入模型</button>
          <button class="button button-primary" type="button" @click="openBuild"><AppIcon name="plus" :size="17" />构建模型</button>
        </div>
      </EmptyState>
      <div v-else-if="models.length" class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>版本</th>
              <th>算法</th>
              <th>data_origin</th>
              <th>状态</th>
              <th>创建时间</th>
              <th><span class="sr-only">操作</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="model in models" :key="modelId(model) ?? modelVersion(model)">
              <td>
                <strong>{{ modelVersion(model) }}</strong>
                <div class="mono id-line">{{ modelId(model) ?? '未返回 ID' }}</div>
              </td>
              <td>
                <span>{{ model?.algorithm_name ?? model?.algorithm ?? '—' }}</span>
                <div class="muted version-line">{{ model?.algorithm_version ?? '' }}</div>
              </td>
              <td>
                <div class="model-origin">
                  <span class="origin-value mono">{{ originOf(model) ?? '未提供' }}</span>
                  <span v-if="isSynthetic(model)" class="synthetic-chip"><AppIcon name="warning" :size="13" />SYNTHETIC_ONLY</span>
                </div>
              </td>
              <td>
                <div class="status-stack">
                  <StatusBadge :status="String(model?.status ?? '')" />
                  <StatusBadge v-if="model?.is_current ?? model?.current ?? model?.is_default" status="active" label="当前版本" />
                </div>
              </td>
              <td>{{ formatDate(model?.created_at) }}</td>
              <td>
                <div class="cell-actions">
                  <button class="button button-ghost" type="button" :disabled="!modelId(model) || detailBusy" @click="openDetail(model)">
                    <AppIcon name="eye" :size="16" />详情
                  </button>
                  <button class="button button-ghost" type="button" :disabled="!modelId(model) || !!actionBusy" @click="runAction('validate', model)">
                    <AppIcon name="play" :size="16" />{{ actionBusy === `validate:${modelId(model)}` ? '校验中' : '校验' }}
                  </button>
                  <button class="button button-ghost" type="button" :disabled="!modelId(model) || !!actionBusy" @click="runAction('publish', model)">
                    <AppIcon name="check" :size="16" />{{ actionBusy === `publish:${modelId(model)}` ? '发布中' : '发布' }}
                  </button>
                  <button class="button button-ghost danger-action" type="button" :disabled="!modelId(model) || !!actionBusy" @click="runAction('retire', model)">
                    <AppIcon name="archive" :size="16" />{{ actionBusy === `retire:${modelId(model)}` ? '停用中' : '停用' }}
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <PaginationBar v-if="models.length || total" :page="page" :page-size="pageSize" :total="total" :busy="listBusy" @change="changePage" />
    </section>

    <BaseModal :open="modal === 'build'" title="从冻结数据集构建" description="输入完整请求 JSON；客户端只做 JSON 对象解析，字段必填性与未知字段由服务端严格 schema 校验。" wide :busy="modalBusy" @close="closeModal">
      <div class="stack">
        <ErrorNotice v-if="modalError" :error="modalError" title="模型构建请求未受理" compact />
        <div class="field">
          <label for="model-build-json">构建请求体</label>
          <textarea id="model-build-json" v-model="buildJson" class="textarea json-editor mono" spellcheck="false" :disabled="modalBusy" placeholder="{}" />
          <p class="field-hint">内容将原样作为 POST /models/build 的 JSON 请求体提交，不自动补充数据来源或绕过真实数据映射门禁。</p>
        </div>
      </div>
      <template #footer>
        <button class="button button-secondary" type="button" :disabled="modalBusy" @click="closeModal">取消</button>
        <button class="button button-primary" type="button" :disabled="modalBusy" @click="submitBuild">
          <span v-if="modalBusy" class="spinner" /><AppIcon v-else name="play" :size="17" />{{ modalBusy ? '提交中' : '提交构建' }}
        </button>
      </template>
    </BaseModal>

    <BaseModal :open="modal === 'import'" title="导入模型包" description="上传 manifest JSON 与安全 NPZ 包，服务端负责 shape、dtype、finite 和 hash 检查。" :busy="modalBusy" @close="closeModal">
      <div class="stack">
        <ErrorNotice v-if="modalError" :error="modalError" title="模型导入请求未受理" compact />
        <div class="field">
          <label for="model-manifest">manifest JSON</label>
          <input id="model-manifest" class="input" type="file" accept=".json,application/json" :disabled="modalBusy" @change="importFiles.manifest = $event.target.files?.[0] ?? null" />
          <p class="field-hint">{{ importFiles.manifest?.name ?? '尚未选择 manifest 文件' }}</p>
        </div>
        <div class="field">
          <label for="model-npz">NPZ 模型包</label>
          <input id="model-npz" class="input" type="file" accept=".npz,application/octet-stream" :disabled="modalBusy" @change="importFiles.npz = $event.target.files?.[0] ?? null" />
          <p class="field-hint">{{ importFiles.npz?.name ?? '尚未选择 NPZ 文件' }}</p>
        </div>
        <div class="notice notice-warning"><AppIcon name="warning" :size="19" /><p>multipart 字段按 manifest、npz 提交；不会将本地文件路径写入请求，也不会伪造导入校验结果。</p></div>
      </div>
      <template #footer>
        <button class="button button-secondary" type="button" :disabled="modalBusy" @click="closeModal">取消</button>
        <button class="button button-clay" type="button" :disabled="modalBusy" @click="submitImport">
          <span v-if="modalBusy" class="spinner" /><AppIcon v-else name="upload" :size="17" />{{ modalBusy ? '上传中' : '上传并导入' }}
        </button>
      </template>
    </BaseModal>

    <BaseModal :open="modal === 'rollback'" title="回滚当前模型" description="从既有版本中选择回滚目标，是否允许回滚及版本状态由服务端校验。" :busy="modalBusy" @close="closeModal">
      <div class="stack">
        <ErrorNotice v-if="modalError" :error="modalError" title="模型回滚未完成" compact />
        <div class="field">
          <label for="rollback-model">目标模型版本</label>
          <select id="rollback-model" v-model="rollbackId" class="select" :disabled="modalBusy">
            <option value="">请选择模型版本</option>
            <option v-for="model in models" :key="modelId(model) ?? modelVersion(model)" :value="modelId(model)" :disabled="!modelId(model)">
              {{ modelVersion(model) }} · {{ model?.status ?? '未知状态' }} · {{ originOf(model) ?? '未提供来源' }}
            </option>
          </select>
          <p class="field-hint">请求体使用所选模型的 model_id；服务端负责验证其是否为可恢复的已验证冻结版本。</p>
        </div>
        <EmptyState v-if="!models.length" icon="models" title="没有可选版本" description="请先刷新模型列表，再选择服务端已存在的回滚目标。" />
      </div>
      <template #footer>
        <button class="button button-secondary" type="button" :disabled="modalBusy" @click="closeModal">取消</button>
        <button class="button button-primary" type="button" :disabled="modalBusy || !rollbackId" @click="submitRollback">
          <span v-if="modalBusy" class="spinner" /><AppIcon v-else name="undo" :size="17" />{{ modalBusy ? '回滚中' : '确认回滚' }}
        </button>
      </template>
    </BaseModal>

    <BaseModal :open="modal === 'detail'" :title="selectedModel ? `模型详情 · ${modelVersion(selectedModel)}` : '模型详情'" description="模型、数据集、阈值、seed、hash 与报告谱系均来自详情接口。" wide :busy="detailBusy || !!actionBusy" @close="closeModal">
      <LoadingState v-if="detailBusy && !selectedModel" label="正在读取模型详情" />
      <ErrorNotice v-else-if="detailError" :error="detailError" title="模型详情未能载入" @retry="loadModel(selectedId)" />
      <EmptyState v-else-if="!selectedModel" icon="models" title="详情为空" description="详情接口未返回可展示的模型对象，请通过 request_id 核对服务端响应。" />
      <div v-else class="stack">
        <div v-if="isSynthetic(selectedModel)" class="synthetic-detail" role="warning">
          <AppIcon name="warning" :size="24" />
          <div><strong>SYNTHETIC_ONLY</strong><p>{{ syntheticWarning(selectedModel) ?? '合成模型，不代表真实效果' }}</p></div>
        </div>
        <ErrorNotice v-if="actionError" :error="actionError" title="模型操作未完成" compact />
        <dl class="definition-list">
          <div><dt>模型 ID</dt><dd class="mono">{{ modelId(selectedModel) ?? '—' }}</dd></div>
          <div><dt>版本</dt><dd>{{ modelVersion(selectedModel) }}</dd></div>
          <div><dt>状态</dt><dd><StatusBadge :status="String(selectedModel?.status ?? '')" /></dd></div>
          <div><dt>data_origin</dt><dd class="mono" :class="{ 'text-clay': isSynthetic(selectedModel) }">{{ originOf(selectedModel) ?? '未提供' }}</dd></div>
          <div><dt>算法</dt><dd>{{ selectedModel?.algorithm_name ?? selectedModel?.algorithm ?? '—' }} {{ selectedModel?.algorithm_version ?? '' }}</dd></div>
          <div><dt>schema_version</dt><dd class="mono">{{ selectedModel?.schema_version ?? '—' }}</dd></div>
          <div><dt>配置版本 ID</dt><dd class="mono">{{ selectedModel?.config_version_id ?? selectedModel?.config_id ?? '—' }}</dd></div>
          <div><dt>当前默认版本</dt><dd>{{ (selectedModel?.is_current ?? selectedModel?.current ?? selectedModel?.is_default) ? '是' : '否' }}</dd></div>
          <div><dt>数据集 manifest hash</dt><dd class="mono">{{ selectedModel?.dataset_manifest_hash ?? '—' }}</dd></div>
          <div><dt>artifact manifest hash</dt><dd class="mono">{{ selectedModel?.artifact_manifest_hash ?? '—' }}</dd></div>
          <div><dt>创建时间</dt><dd>{{ formatDate(selectedModel?.created_at) }}</dd></div>
          <div><dt>发布时间</dt><dd>{{ formatDate(selectedModel?.published_at) }}</dd></div>
        </dl>
        <div class="button-row detail-actions">
          <button class="button button-secondary" type="button" :disabled="!!actionBusy" @click="runAction('validate', selectedModel)"><AppIcon name="play" :size="17" />校验</button>
          <button class="button button-primary" type="button" :disabled="!!actionBusy" @click="runAction('publish', selectedModel)"><AppIcon name="check" :size="17" />发布</button>
          <button class="button button-danger" type="button" :disabled="!!actionBusy" @click="runAction('retire', selectedModel)"><AppIcon name="archive" :size="17" />停用</button>
        </div>
        <div class="detail-section">
          <h3>阈值与 seed</h3>
          <pre class="code-block">{{ pretty({ thresholds: selectedModel?.thresholds_json ?? selectedModel?.thresholds ?? null, seed: selectedModel?.seed_json ?? selectedModel?.seed ?? null }) }}</pre>
        </div>
        <div class="detail-section">
          <h3>服务端返回的完整模型对象</h3>
          <pre class="code-block detail-json">{{ pretty(selectedModel) }}</pre>
        </div>
      </div>
      <template #footer>
        <button class="button button-secondary" type="button" :disabled="detailBusy || !!actionBusy" @click="closeModal">关闭</button>
      </template>
    </BaseModal>
  </div>
</template>

<style scoped>
.button {
  min-height: 44px;
}
.origin-notice,
.synthetic-detail {
  display: flex;
  align-items: flex-start;
  gap: 13px;
  padding: 16px 18px;
  color: #efbc9d;
  border: 1px solid rgba(217, 139, 103, 0.42);
  border-radius: var(--radius);
  background: linear-gradient(105deg, rgba(217, 139, 103, 0.14), rgba(217, 139, 103, 0.035));
}
.origin-notice > svg,
.synthetic-detail > svg {
  flex: 0 0 auto;
  margin-top: 2px;
  color: var(--clay);
}
.origin-notice strong,
.synthetic-detail strong {
  display: block;
  margin-bottom: 5px;
  color: var(--clay);
  font-family: "Cascadia Code", Consolas, monospace;
  font-size: 12px;
  letter-spacing: 0.06em;
}
.origin-notice p,
.synthetic-detail p {
  margin: 0;
  color: #c9a995;
  font-size: 12px;
  line-height: 1.7;
}
.result-receipt {
  padding: 14px 17px;
  border: 1px solid var(--line-bright);
  border-radius: var(--radius);
  background: rgba(17, 24, 37, 0.88);
}
.receipt-heading {
  display: flex;
  align-items: center;
  gap: 9px;
  color: var(--green);
}
.receipt-heading strong {
  color: var(--text);
  font-size: 12px;
}
.receipt-close {
  margin: -10px -8px -10px auto;
}
.receipt-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 9px;
  color: var(--muted);
  font-size: 10px;
  overflow-wrap: anywhere;
}
.receipt-warning {
  margin: 10px 0 0;
  color: var(--clay);
  font-size: 12px;
  font-weight: 600;
}
.id-line,
.version-line {
  margin-top: 5px;
  font-size: 9px;
}
.id-line {
  max-width: 210px;
  overflow: hidden;
  color: var(--muted);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.model-origin,
.status-stack {
  display: flex;
  align-items: flex-start;
  flex-direction: column;
  gap: 7px;
}
.origin-value {
  color: var(--text-soft);
  font-size: 11px;
}
.synthetic-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 7px;
  color: #f1ae89;
  border: 1px solid rgba(217, 139, 103, 0.38);
  border-radius: 5px;
  background: var(--clay-dim);
  font-family: "Cascadia Code", Consolas, monospace;
  font-size: 9px;
  font-weight: 700;
  white-space: nowrap;
}
.danger-action {
  color: var(--red);
}
.json-editor {
  min-height: 320px;
  tab-size: 2;
}
.detail-actions {
  padding: 14px;
  border: 1px solid var(--line-soft);
  border-radius: var(--radius);
  background: rgba(8, 12, 19, 0.45);
}
.detail-section h3 {
  margin: 0 0 10px;
  color: var(--text-soft);
  font-size: 12px;
}
.detail-json {
  max-height: 420px;
}
@media (max-width: 640px) {
  .origin-notice,
  .synthetic-detail {
    padding: 14px;
  }
  .receipt-meta {
    flex-direction: column;
  }
}
</style>
<script setup>
import { onMounted, reactive, ref } from 'vue'
import { configsApi } from '../api/resources.js'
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
const configs = ref([])
const page = ref(1)
const pageSize = ref(DEFAULT_PAGE_SIZE)
const total = ref(0)
const listBusy = ref(false)
const listError = ref(null)
const selectedId = ref('')
const selectedConfig = ref(null)
const detailBusy = ref(false)
const detailError = ref(null)
const modal = ref('')
const saveBusy = ref(false)
const formError = ref(null)
const actionBusy = ref(false)
const actionError = ref(null)
const actionContext = reactive({ action: '', id: '', label: '', lockVersion: '' })
const createForm = reactive({ name: '', version: '', schemaVersion: 'algorithm-config.v1', configJson: '{}' })
const editForm = reactive({ configJson: '{}', lockVersion: '' })

const actionNames = {
  validate: '配置校验',
  publish: '配置发布',
  retire: '配置停用'
}

function configId(config) {
  return config?.config_id ?? config?.config_version_id ?? config?.id ?? config?.version_id ?? null
}


function configName(config) {
  return config?.name ?? config?.config_name ?? '未命名配置'
}

function configVersion(config) {
  return config?.version ?? config?.config_version ?? shortId(configId(config))
}

function configJson(config) {
  return config?.config_json ?? config?.configuration ?? config?.config ?? null
}

function isDraft(config) {
  return String(config?.status ?? '').toLowerCase() === 'draft'
}


function optionalLock(value) {
  if (value === '' || value === null || value === undefined) return null
  const number = Number(value)
  if (!Number.isInteger(number) || number < 0) {
    throw localError('expected_lock_version 必须是大于或等于 0 的整数', 'INVALID_LOCK_VERSION')
  }
  return number
}


async function loadConfigs(notify = true) {
  listBusy.value = true
  listError.value = null
  try {
    const response = await configsApi.list({ page: page.value, page_size: pageSize.value })
    const result = listOf(response)
    configs.value = Array.isArray(result.items) ? result.items : []
    page.value = Number.isFinite(result.page) && result.page > 0 ? result.page : page.value
    pageSize.value = Number.isFinite(result.pageSize) && result.pageSize > 0 ? result.pageSize : pageSize.value
    total.value = Number.isFinite(result.total) ? result.total : configs.value.length
    if (notify) notifySuccess(ui,'配置列表已更新', response)
    return true
  } catch (error) {
    showError(ui,error, listError)
    return false
  } finally {
    listBusy.value = false
  }
}

async function loadConfig(id, notify = true) {
  if (!id) {
    showError(ui,localError('缺少配置 ID，无法读取详情', 'CONFIG_ID_REQUIRED'), detailError)
    return null
  }
  detailBusy.value = true
  detailError.value = null
  try {
    const response = await configsApi.get(id)
    selectedConfig.value = entityFrom(response, ['config', 'config_version'])
    if (notify) notifySuccess(ui,'配置详情已加载', response)
    return selectedConfig.value
  } catch (error) {
    showError(ui,error, detailError)
    return null
  } finally {
    detailBusy.value = false
  }
}

function openCreate() {
  createForm.name = ''
  createForm.version = ''
  createForm.schemaVersion = 'algorithm-config.v1'
  createForm.configJson = '{}'
  formError.value = null
  modal.value = 'create'
}

function openDetail(config) {
  selectedId.value = configId(config) ?? ''
  selectedConfig.value = null
  detailError.value = null
  modal.value = 'detail'
  loadConfig(selectedId.value)
}

async function openEditor(config) {
  if (!isDraft(config)) {
    openDetail(config)
    return
  }
  selectedId.value = configId(config) ?? ''
  selectedConfig.value = null
  editForm.configJson = '{}'
  editForm.lockVersion = ''
  formError.value = null
  modal.value = 'edit'
  const detail = await loadConfig(selectedId.value, false)
  if (detail && modal.value === 'edit') {
    editForm.configJson = JSON.stringify(configJson(detail) ?? {}, null, 2)
    editForm.lockVersion = detail?.lock_version ?? ''
  }
}

function closeModal() {
  if (saveBusy.value || detailBusy.value || actionBusy.value) return
  modal.value = ''
  formError.value = null
  actionError.value = null
}

async function submitCreate() {
  formError.value = null
  let body
  try {
    if (!createForm.name.trim()) throw localError('请填写配置名称', 'CONFIG_NAME_REQUIRED')
    if (!createForm.version.trim()) throw localError('请填写配置版本', 'CONFIG_VERSION_REQUIRED')
    body = {
      name: createForm.name.trim(),
      version: createForm.version.trim(),
      config_json: parseJsonObject(createForm.configJson, '配置', '配置内容')
    }
    if (createForm.schemaVersion.trim()) body.schema_version = createForm.schemaVersion.trim()
  } catch (error) {
    showError(ui,error, formError)
    return
  }
  saveBusy.value = true
  try {
    const response = await configsApi.create(body)
    notifySuccess(ui,'配置草稿已创建', response)
    modal.value = ''
    await loadConfigs(false)
  } catch (error) {
    showError(ui,error, formError)
  } finally {
    saveBusy.value = false
  }
}

async function submitEdit() {
  formError.value = null
  let body
  try {
    body = { config_json: parseJsonObject(editForm.configJson, '配置', '配置内容') }
    const lock = optionalLock(editForm.lockVersion)
    if (lock !== null) body.expected_lock_version = lock
  } catch (error) {
    showError(ui,error, formError)
    return
  }
  saveBusy.value = true
  try {
    const response = await configsApi.update(selectedId.value, body)
    selectedConfig.value = entityFrom(response, ['config', 'config_version'])
    notifySuccess(ui,'配置草稿已更新', response)
    modal.value = ''
    await loadConfigs(false)
  } catch (error) {
    showError(ui,error, formError)
  } finally {
    saveBusy.value = false
  }
}

function openAction(action, config) {
  actionContext.action = action
  actionContext.id = configId(config) ?? ''
  actionContext.label = `${configName(config)} · ${configVersion(config)}`
  actionContext.lockVersion = ''
  actionError.value = null
  modal.value = 'action'
}

async function submitAction() {
  actionError.value = null
  let body = {}
  try {
    const lock = optionalLock(actionContext.lockVersion)
    if (lock !== null) body.expected_lock_version = lock
  } catch (error) {
    showError(ui,error, actionError)
    return
  }
  if (!actionContext.id) {
    showError(ui,localError('缺少配置 ID，无法执行操作', 'CONFIG_ID_REQUIRED'), actionError)
    return
  }
  actionBusy.value = true
  const action = actionContext.action
  try {
    const response = await configsApi[action](actionContext.id, body)
    notifySuccess(ui,`${actionNames[action]}接口调用成功`, response)
    modal.value = ''
    await loadConfigs(false)
    if (selectedId.value === actionContext.id && selectedConfig.value) await loadConfig(selectedId.value, false)
  } catch (error) {
    showError(ui,error, actionError)
  } finally {
    actionBusy.value = false
  }
}

function changePage(value) {
  if (listBusy.value || value < 1) return
  page.value = value
  loadConfigs()
}

onMounted(() => loadConfigs())
</script>

<template>
  <div class="stack">
    <PageHeader
      eyebrow="CONFIGURATION GOVERNANCE"
      title="配置版本"
      description="草稿、校验、发布和停用均调用真实配置 API；已发布配置保持不可变，锁版本仅在表单填写时提交。"
    >
      <template #actions>
        <button class="button button-secondary" type="button" :disabled="listBusy" @click="loadConfigs()"><AppIcon name="refresh" :size="17" />刷新</button>
        <button class="button button-primary" type="button" :disabled="saveBusy" @click="openCreate"><AppIcon name="plus" :size="17" />新建草稿</button>
      </template>
    </PageHeader>

    <div class="notice">
      <AppIcon name="lock" :size="20" />
      <p>配置内容由可编辑 JSON 原样提交。算法 schema、数值范围与兼容性由服务端 validate 判定，页面不会把接口调用成功表述为校验通过。</p>
    </div>

    <ErrorNotice v-if="listError" :error="listError" title="配置列表未能载入" @retry="loadConfigs()" />

    <section class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title"><AppIcon name="configs" :size="19" />版本清单</h2>
          <p>列表数据来自 GET /configs；草稿可编辑，其他状态仅查看并执行受控状态操作。</p>
        </div>
        <span v-if="listBusy" class="cluster muted"><span class="spinner" />正在同步</span>
      </div>
      <LoadingState v-if="listBusy && !configs.length" label="正在读取配置版本" />
      <EmptyState
        v-else-if="!configs.length && !listError"
        icon="configs"
        title="暂无配置版本"
        description="GET /configs 当前未返回配置记录，可创建一份真实草稿后再进行校验与发布。"
      >
        <button class="button button-primary" type="button" @click="openCreate"><AppIcon name="plus" :size="17" />新建草稿</button>
      </EmptyState>
      <div v-else-if="configs.length" class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>配置</th>
              <th>版本</th>
              <th>schema_version</th>
              <th>状态</th>
              <th>SHA-256</th>
              <th>创建时间</th>
              <th><span class="sr-only">操作</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="config in configs" :key="configId(config) ?? `${configName(config)}-${configVersion(config)}`">
              <td>
                <strong>{{ configName(config) }}</strong>
                <div class="mono id-line">{{ configId(config) ?? '未返回 ID' }}</div>
              </td>
              <td class="mono">{{ configVersion(config) }}</td>
              <td class="mono">{{ config?.schema_version ?? '—' }}</td>
              <td><StatusBadge :status="String(config?.status ?? '')" /></td>
              <td><span class="mono hash-value" :title="config?.sha256">{{ config?.sha256 ? shortId(config.sha256, 12) : '—' }}</span></td>
              <td>{{ formatDate(config?.created_at) }}</td>
              <td>
                <div class="cell-actions">
                  <button class="button button-ghost" type="button" :disabled="!configId(config) || detailBusy" @click="openDetail(config)"><AppIcon name="eye" :size="16" />查看</button>
                  <button v-if="isDraft(config)" class="button button-ghost" type="button" :disabled="!configId(config) || detailBusy" @click="openEditor(config)"><AppIcon name="edit" :size="16" />编辑</button>
                  <button class="button button-ghost" type="button" :disabled="!configId(config) || actionBusy" @click="openAction('validate', config)"><AppIcon name="play" :size="16" />校验</button>
                  <button class="button button-ghost" type="button" :disabled="!configId(config) || actionBusy" @click="openAction('publish', config)"><AppIcon name="check" :size="16" />发布</button>
                  <button class="button button-ghost retire-action" type="button" :disabled="!configId(config) || actionBusy" @click="openAction('retire', config)"><AppIcon name="archive" :size="16" />停用</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <PaginationBar v-if="configs.length || total" :page="page" :page-size="pageSize" :total="total" :busy="listBusy" @change="changePage" />
    </section>

    <BaseModal :open="modal === 'create'" title="新建配置草稿" description="name 与 version 组成版本标识，config_json 保存算法配置对象。" wide :busy="saveBusy" @close="closeModal">
      <div class="stack">
        <ErrorNotice v-if="formError" :error="formError" title="草稿未创建" compact />
        <div class="form-grid">
          <div class="field">
            <label for="config-name">配置名称</label>
            <input id="config-name" v-model="createForm.name" class="input" type="text" maxlength="128" :disabled="saveBusy" placeholder="输入配置名称" />
          </div>
          <div class="field">
            <label for="config-version">版本</label>
            <input id="config-version" v-model="createForm.version" class="input mono" type="text" maxlength="64" :disabled="saveBusy" placeholder="输入版本标识" />
          </div>
          <div class="field field-full">
            <label for="config-schema">schema_version</label>
            <input id="config-schema" v-model="createForm.schemaVersion" class="input mono" type="text" maxlength="32" :disabled="saveBusy" />
          </div>
          <div class="field field-full">
            <label for="config-create-json">config_json</label>
            <textarea id="config-create-json" v-model="createForm.configJson" class="textarea json-editor mono" spellcheck="false" :disabled="saveBusy" placeholder="{}" />
            <p class="field-hint">仅接受严格 JSON 对象；字段和数值是否兼容由 POST /configs 与后续 validate 接口判定。</p>
          </div>
        </div>
      </div>
      <template #footer>
        <button class="button button-secondary" type="button" :disabled="saveBusy" @click="closeModal">取消</button>
        <button class="button button-primary" type="button" :disabled="saveBusy" @click="submitCreate"><span v-if="saveBusy" class="spinner" /><AppIcon v-else name="save" :size="17" />{{ saveBusy ? '创建中' : '创建草稿' }}</button>
      </template>
    </BaseModal>

    <BaseModal :open="modal === 'edit'" :title="selectedConfig ? `编辑草稿 · ${configVersion(selectedConfig)}` : '编辑配置草稿'" description="仅草稿允许修改；锁版本留空时不发送 expected_lock_version。" wide :busy="saveBusy || detailBusy" @close="closeModal">
      <LoadingState v-if="detailBusy && !selectedConfig" label="正在读取草稿内容" />
      <ErrorNotice v-else-if="detailError" :error="detailError" title="草稿内容未能载入" @retry="loadConfig(selectedId)" />
      <EmptyState v-else-if="!selectedConfig" icon="configs" title="草稿详情为空" description="详情接口未返回可编辑的配置对象，请核对响应中的 request_id。" />
      <div v-else class="stack">
        <ErrorNotice v-if="formError" :error="formError" title="草稿未更新" compact />
        <dl class="definition-list">
          <div><dt>配置名称</dt><dd>{{ configName(selectedConfig) }}</dd></div>
          <div><dt>版本</dt><dd class="mono">{{ configVersion(selectedConfig) }}</dd></div>
          <div><dt>schema_version</dt><dd class="mono">{{ selectedConfig?.schema_version ?? '—' }}</dd></div>
          <div><dt>状态</dt><dd><StatusBadge :status="String(selectedConfig?.status ?? '')" /></dd></div>
        </dl>
        <div class="field">
          <label for="config-edit-json">config_json</label>
          <textarea id="config-edit-json" v-model="editForm.configJson" class="textarea json-editor mono" spellcheck="false" :disabled="saveBusy" />
        </div>
        <div class="field">
          <label for="config-edit-lock">expected_lock_version（可选）</label>
          <input id="config-edit-lock" v-model="editForm.lockVersion" class="input mono" type="number" min="0" step="1" :disabled="saveBusy" placeholder="留空则不携带" />
          <p class="field-hint">若详情返回 lock_version 已自动填入；发生冲突时以服务端 LOCK_VERSION_CONFLICT 响应为准。</p>
        </div>
      </div>
      <template #footer>
        <button class="button button-secondary" type="button" :disabled="saveBusy || detailBusy" @click="closeModal">取消</button>
        <button class="button button-primary" type="button" :disabled="saveBusy || detailBusy || !selectedConfig" @click="submitEdit"><span v-if="saveBusy" class="spinner" /><AppIcon v-else name="save" :size="17" />{{ saveBusy ? '保存中' : '保存草稿' }}</button>
      </template>
    </BaseModal>

    <BaseModal :open="modal === 'detail'" :title="selectedConfig ? `配置详情 · ${configVersion(selectedConfig)}` : '配置详情'" description="配置内容、哈希、状态与时间戳均来自 GET /configs/{config_id}。" wide :busy="detailBusy" @close="closeModal">
      <LoadingState v-if="detailBusy && !selectedConfig" label="正在读取配置详情" />
      <ErrorNotice v-else-if="detailError" :error="detailError" title="配置详情未能载入" @retry="loadConfig(selectedId)" />
      <EmptyState v-else-if="!selectedConfig" icon="configs" title="详情为空" description="详情接口未返回可展示的配置对象，请通过 request_id 核对服务端响应。" />
      <div v-else class="stack">
        <dl class="definition-list">
          <div><dt>配置 ID</dt><dd class="mono">{{ configId(selectedConfig) ?? '—' }}</dd></div>
          <div><dt>名称</dt><dd>{{ configName(selectedConfig) }}</dd></div>
          <div><dt>版本</dt><dd class="mono">{{ configVersion(selectedConfig) }}</dd></div>
          <div><dt>状态</dt><dd><StatusBadge :status="String(selectedConfig?.status ?? '')" /></dd></div>
          <div><dt>schema_version</dt><dd class="mono">{{ selectedConfig?.schema_version ?? '—' }}</dd></div>
          <div><dt>lock_version</dt><dd class="mono">{{ selectedConfig?.lock_version ?? '未返回' }}</dd></div>
          <div><dt>SHA-256</dt><dd class="mono">{{ selectedConfig?.sha256 ?? '—' }}</dd></div>
          <div><dt>创建时间</dt><dd>{{ formatDate(selectedConfig?.created_at) }}</dd></div>
          <div><dt>发布时间</dt><dd>{{ formatDate(selectedConfig?.published_at) }}</dd></div>
          <div><dt>校验时间</dt><dd>{{ formatDate(selectedConfig?.validated_at) }}</dd></div>
        </dl>
        <div>
          <h3 class="section-title">config_json</h3>
          <pre class="code-block detail-json">{{ pretty(configJson(selectedConfig)) }}</pre>
        </div>
        <div v-if="selectedConfig?.validation_json">
          <h3 class="section-title">validation_json</h3>
          <pre class="code-block">{{ pretty(selectedConfig.validation_json) }}</pre>
        </div>
      </div>
      <template #footer>
        <button v-if="isDraft(selectedConfig)" class="button button-primary" type="button" :disabled="detailBusy" @click="openEditor(selectedConfig)"><AppIcon name="edit" :size="17" />编辑草稿</button>
        <button class="button button-secondary" type="button" :disabled="detailBusy" @click="closeModal">关闭</button>
      </template>
    </BaseModal>

    <BaseModal :open="modal === 'action'" :title="actionNames[actionContext.action] ?? '配置操作'" :description="actionContext.label" :busy="actionBusy" @close="closeModal">
      <div class="stack">
        <ErrorNotice v-if="actionError" :error="actionError" title="配置操作未完成" compact />
        <div class="notice"><AppIcon name="info" :size="19" /><p>将调用 {{ actionContext.action }} 接口。空请求体为 {}；填写锁版本后仅增加 expected_lock_version 字段。</p></div>
        <div class="field">
          <label for="config-action-lock">expected_lock_version（可选）</label>
          <input id="config-action-lock" v-model="actionContext.lockVersion" class="input mono" type="number" min="0" step="1" :disabled="actionBusy" placeholder="留空则不携带" />
        </div>
      </div>
      <template #footer>
        <button class="button button-secondary" type="button" :disabled="actionBusy" @click="closeModal">取消</button>
        <button class="button" :class="actionContext.action === 'retire' ? 'button-danger' : 'button-primary'" type="button" :disabled="actionBusy" @click="submitAction">
          <span v-if="actionBusy" class="spinner" /><AppIcon v-else :name="actionContext.action === 'retire' ? 'archive' : actionContext.action === 'publish' ? 'check' : 'play'" :size="17" />
          {{ actionBusy ? '提交中' : `确认${actionNames[actionContext.action] ?? '操作'}` }}
        </button>
      </template>
    </BaseModal>
  </div>
</template>

<style scoped>
.button {
  min-height: 44px;
}
.id-line {
  max-width: 190px;
  margin-top: 5px;
  overflow: hidden;
  color: var(--muted);
  font-size: 9px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.hash-value {
  color: var(--muted);
  font-size: 10px;
}
.retire-action {
  color: var(--red);
}
.json-editor {
  min-height: 330px;
  tab-size: 2;
}
.section-title {
  margin: 0 0 10px;
  color: var(--text-soft);
  font-size: 12px;
}
.detail-json {
  max-height: 460px;
}
</style>
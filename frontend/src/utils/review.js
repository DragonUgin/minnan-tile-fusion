export const operationLabels = {
  crop_rect: '矩形裁剪',
  rotate: '任意旋转',
  rotate_90: '90° 步进',
  mask_rect: '矩形遮罩',
  mask_polygon: '多边形遮罩',
  perspective_rectify: '二维透视校正',
  perspective_suggestion_applied: '采纳透视建议'
}

export function clamp(value, min = 0, max = 1) {
  return Math.min(max, Math.max(min, value))
}

export function normalizePoint(point, width, height) {
  if (!width || !height) throw new Error('画布尺寸无效，无法转换坐标')
  const result = { x: point.x / width, y: point.y / height }
  if (!Number.isFinite(result.x) || !Number.isFinite(result.y)) throw new Error('坐标必须是有限数值')
  return { x: clamp(result.x), y: clamp(result.y) }
}

export function normalizeRect(rect, width, height) {
  const left = Math.min(rect.left, rect.left + rect.width)
  const top = Math.min(rect.top, rect.top + rect.height)
  const normalized = {
    x: clamp(left / width),
    y: clamp(top / height),
    width: clamp(Math.abs(rect.width) / width),
    height: clamp(Math.abs(rect.height) / height)
  }
  if (normalized.width <= 0 || normalized.height <= 0) throw new Error('选区面积必须大于零')
  if (normalized.x + normalized.width > 1 || normalized.y + normalized.height > 1) throw new Error('选区超出当前图像边界')
  return normalized
}

export function polygonArea(points) {
  return Math.abs(points.reduce((sum, point, index) => {
    const next = points[(index + 1) % points.length]
    return sum + point.x * next.y - next.x * point.y
  }, 0) / 2)
}

export function validateRect(rect) {
  if (!rect || ['x', 'y', 'width', 'height'].some(key => !Number.isFinite(rect[key]))) throw new Error('矩形坐标必须是有限数值')
  if (rect.x < 0 || rect.y < 0 || rect.width <= 0 || rect.height <= 0 || rect.x + rect.width > 1 || rect.y + rect.height > 1) throw new Error('矩形必须位于标准化画布内且面积大于零')
  return true
}

function orientation(a, b, c) {
  return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)
}

function onSegment(a, b, point) {
  return point.x >= Math.min(a.x, b.x) - 1e-9 && point.x <= Math.max(a.x, b.x) + 1e-9 && point.y >= Math.min(a.y, b.y) - 1e-9 && point.y <= Math.max(a.y, b.y) + 1e-9
}

function segmentsIntersect(a, b, c, d) {
  const first = orientation(a, b, c)
  const second = orientation(a, b, d)
  const third = orientation(c, d, a)
  const fourth = orientation(c, d, b)
  if (((first > 1e-9 && second < -1e-9) || (first < -1e-9 && second > 1e-9)) && ((third > 1e-9 && fourth < -1e-9) || (third < -1e-9 && fourth > 1e-9))) return true
  return (Math.abs(first) <= 1e-9 && onSegment(a, b, c)) || (Math.abs(second) <= 1e-9 && onSegment(a, b, d)) || (Math.abs(third) <= 1e-9 && onSegment(c, d, a)) || (Math.abs(fourth) <= 1e-9 && onSegment(c, d, b))
}

export function validatePolygon(points) {
  if (!Array.isArray(points) || points.length < 3) throw new Error('多边形至少需要三个不同顶点')
  if (points.some(point => !Number.isFinite(point.x) || !Number.isFinite(point.y) || point.x < 0 || point.x > 1 || point.y < 0 || point.y > 1)) throw new Error('多边形坐标必须位于 [0,1] 标准化画布内')
  if (new Set(points.map(point => `${point.x.toFixed(9)},${point.y.toFixed(9)}`)).size !== points.length) throw new Error('多边形顶点不能重复')
  if (polygonArea(points) < 0.000001) throw new Error('多边形面积不能为零')
  for (let first = 0; first < points.length; first += 1) {
    const firstNext = (first + 1) % points.length
    for (let second = first + 1; second < points.length; second += 1) {
      const secondNext = (second + 1) % points.length
      if (first === second || firstNext === second || secondNext === first) continue
      if (segmentsIntersect(points[first], points[firstNext], points[second], points[secondNext])) throw new Error('多边形不能自交，请调整顶点')
    }
  }
  return true
}

export function validateQuad(points) {
  validatePolygon(points)
  if (points.length !== 4) throw new Error('透视校正必须包含四个顶点')
  return true
}

export function taskFrom(payload) {
  return payload?.task ?? payload ?? {}
}

export function originalAssetFrom(payload) {
  const task = taskFrom(payload)
  return payload?.original_asset ?? task.original_asset ?? payload?.assets?.find(item => item.role === 'original') ?? task.assets?.find(item => item.role === 'original') ?? null
}

export function currentVersionFrom(payload) {
  const task = taskFrom(payload)
  return payload?.current_version ?? task.current_version ?? payload?.asset_version ?? task.asset_version ?? null
}

export function currentAssetFrom(payload) {
  const task = taskFrom(payload)
  const version = currentVersionFrom(payload)
  return payload?.current_asset ?? payload?.processed_asset ?? version?.asset ?? task.current_asset ?? payload?.assets?.find(item => item.role === 'current') ?? null
}

export function assetIdOf(asset) {
  return asset?.asset_id ?? asset?.id ?? asset?.derived_asset_id ?? null
}

export function attemptFrom(payload) {
  const task = taskFrom(payload)
  return payload?.latest_attempt ?? payload?.attempt ?? task.latest_attempt ?? task.attempt ?? null
}

export function candidatesFrom(payload) {
  const attempt = attemptFrom(payload)
  return payload?.candidates ?? attempt?.candidates ?? attempt?.recognition?.candidates ?? []
}

export function modelFrom(payload) {
  const attempt = attemptFrom(payload)
  return payload?.model ?? attempt?.model ?? attempt?.model_snapshot ?? {}
}

export function qualityFrom(payload) {
  const attempt = attemptFrom(payload)
  return payload?.quality ?? attempt?.quality ?? attempt?.evidence?.quality ?? {}
}

export function operationLabel(operation) {
  const name = operationLabels[operation.type] ?? operation.type
  if (operation.type === 'rotate') return `${name} ${operation.angle_degrees}°`
  if (operation.type === 'rotate_90') return `${name} ${operation.quarter_turns * 90}°`
  if (operation.type?.startsWith('mask_')) return `${name} · ${operation.mode === 'keep' ? '保留' : '移除'}`
  return name
}
export function nearestSampleOf(candidate) {
  if (!candidate) return null
  const direct = candidate.nearest_sample
  if (direct && (direct.asset_id || direct.sample_id)) return direct
  const nested = candidate.evidence?.nearest_sample ?? candidate.evidence_json?.nearest_sample
  return nested && (nested.asset_id || nested.sample_id) ? nested : null
}

export function referenceFromCandidate(candidate) {
  if (!candidate) return null
  const pattern = candidate.pattern ?? {}
  const nested = candidate.reference ?? {}
  const nearest = nearestSampleOf(candidate)
  const imageUrl = candidate.reference_image_url ?? nearest?.image_url ?? pattern.reference_image_url ?? nested.image_url ?? ''
  if (!imageUrl) return null
  return {
    imageUrl: String(imageUrl),
    patternId: candidate.pattern_id ?? pattern.pattern_id ?? pattern.id ?? '',
    patternCode: candidate.pattern_code ?? candidate.code ?? pattern.code ?? '',
    patternName: candidate.pattern_name ?? candidate.name ?? pattern.name ?? '',
    sampleId: candidate.reference_sample_id ?? nearest?.sample_id ?? pattern.reference_sample_id ?? nested.sample_id ?? '',
    assetId: candidate.reference_asset_id ?? nearest?.asset_id ?? pattern.reference_asset_id ?? nested.asset_id ?? '',
    archiveNo: candidate.reference_archive_no ?? nearest?.archive_no ?? pattern.reference_archive_no ?? nested.archive_no ?? '',
    siteName: candidate.reference_site_name ?? nearest?.site_name ?? pattern.reference_site_name ?? nested.site_name ?? '',
    originalFilename: candidate.reference_original_filename ?? nearest?.original_filename ?? pattern.reference_original_filename ?? nested.original_filename ?? '',
    sampleDistance: nearest?.distance ?? null,
    sampleMatchedBy: nearest?.matched_by ?? '',
    isExactMatch: nearest?.is_exact_match === true,
    distance: candidate.distance ?? null,
    rank: candidate.rank ?? null
  }
}

export function patternSamplesOf(candidate) {
  if (!candidate) return []
  const direct = candidate.pattern_samples
  if (Array.isArray(direct)) return direct
  const nested = candidate.evidence?.pattern_samples ?? candidate.evidence_json?.pattern_samples
  return Array.isArray(nested) ? nested : []
}

export function sampleSiteNameOf(sample) {
  return sample?.site_name || sample?.archive_no || '未标注地点'
}

export function sampleSiteSummary(samples) {
  const list = Array.isArray(samples) ? samples : []
  const counts = new Map()
  for (const sample of list) {
    const name = sampleSiteNameOf(sample)
    counts.set(name, (counts.get(name) ?? 0) + 1)
  }
  return [...counts.entries()].map(([name, count]) => ({ name, count }))
}

function gatePassedOf(candidate) {
  if (!candidate) return false
  const value = candidate.gate_passed ?? candidate.gate?.passed ?? candidate.gate_result?.passed ?? candidate.evidence?.gate_passed
  return value === true
}

export function topReferenceFrom(candidates, decision = null) {
  const list = Array.isArray(candidates) ? candidates : []
  const level = decision?.level ?? ''
  if (level === 'novel') return null
  const ranked = [...list].sort((a, b) => (a?.rank ?? Number.MAX_SAFE_INTEGER) - (b?.rank ?? Number.MAX_SAFE_INTEGER))
  const top = ranked.find(candidate => gatePassedOf(candidate)) ?? (level === 'candidate' ? ranked[0] : undefined)
  return referenceFromCandidate(top)
}
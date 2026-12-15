/* 接口层：统一解包 {data} / {error}，带会话守卫与角色分流。 */

const JSON_HEADERS = { "Content-Type": "application/json" };

export class ApiError extends Error {
  constructor(status, code, message, details) {
    super(message || code || "请求失败");
    this.status = status;
    this.code = code || "UNKNOWN";
    this.details = details || {};
  }
}

async function unwrap(response) {
  let body = null;
  try {
    body = await response.json();
  } catch (_) {
    body = null;
  }
  if (response.ok) return body ? body.data : null;
  const error = (body && body.error) || {};
  throw new ApiError(response.status, error.code, error.message, error.details);
}

export const api = {
  async get(path) {
    return unwrap(await fetch(`/api/v1${path}`, { credentials: "same-origin", headers: { Accept: "application/json" } }));
  },
  async post(path, payload, headers) {
    return unwrap(
      await fetch(`/api/v1${path}`, {
        method: "POST",
        credentials: "same-origin",
        headers: { ...JSON_HEADERS, Accept: "application/json", ...(headers || {}) },
        body: payload === undefined ? undefined : JSON.stringify(payload),
      }),
    );
  },
  async put(path, payload) {
    return unwrap(
      await fetch(`/api/v1${path}`, {
        method: "PUT",
        credentials: "same-origin",
        headers: { ...JSON_HEADERS, Accept: "application/json" },
        body: JSON.stringify(payload ?? {}),
      }),
    );
  },
  async patch(path, payload) {
    return unwrap(
      await fetch(`/api/v1${path}`, {
        method: "PATCH",
        credentials: "same-origin",
        headers: { ...JSON_HEADERS, Accept: "application/json" },
        body: JSON.stringify(payload ?? {}),
      }),
    );
  },
  async del(path) {
    return unwrap(await fetch(`/api/v1${path}`, { method: "DELETE", credentials: "same-origin" }));
  },
  async upload(path, formData, headers) {
    return unwrap(
      await fetch(`/api/v1${path}`, {
        method: "POST",
        credentials: "same-origin",
        headers: { Accept: "application/json", ...(headers || {}) },
        body: formData,
      }),
    );
  },
};

export function assetUrl(assetId) {
  return assetId ? `/api/v1/assets/${assetId}/content` : null;
}

export function referenceUrl(patternId) {
  return patternId ? `/api/v1/patterns/${patternId}/reference-image` : null;
}

/** 读取当前会话；未登录返回 null。 */
export async function currentUser() {
  try {
    return await api.get("/auth/me");
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return null;
    throw error;
  }
}

export function landingFor(user) {
  if (!user) return "/";
  return user.role === "admin" ? "/admin" : "/user";
}

/** 页面守卫：要求登录且角色匹配，否则跳转。 */
export async function requireRole(...roles) {
  const user = await currentUser();
  if (!user) {
    location.replace("/");
    return new Promise(() => {});
  }
  if (!roles.includes(user.role)) {
    location.replace(landingFor(user));
    return new Promise(() => {});
  }
  return user;
}

export async function logout() {
  try {
    await api.post("/auth/logout");
  } catch (_) {
    /* 会话已失效也视为登出成功 */
  }
  location.replace("/");
}

export function describeError(error) {
  if (error instanceof ApiError) return error.message || error.code;
  if (error && error.name === "TypeError") return "网络不通，请检查连接后重试";
  return (error && error.message) || "出错了，请重试";
}

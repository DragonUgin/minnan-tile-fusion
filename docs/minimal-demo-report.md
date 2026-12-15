# 最小逻辑闭环验证报告

生成时间：2026-11-19

## 结论

最小演示闭环已打通：用户上传、图像校验、自动识别、Top-K 候选、管理员分派、复核员开始复核、裁剪版本保存、预览、重新识别、人工确认。

## 已修复问题

1. 浏览器非安全上下文调用 crypto.subtle.digest 导致的上传前崩溃。现在不可用时不伪造哈希，交由服务端完成真实校验和去重。
2. 创建任务时同时写入 task 与 root AssetVersion，触发 current pointer 约束。现在改为 asset/task -> root version -> current pointer 三段 flush。
3. 复核裁剪版本时提前写入 current_asset_version_id。现在改为先创建派生资产并 flush 版本，再更新任务指针和 lock_version。
4. 四个演示账号、合成图案名称和欢迎语的编码问题已修复为中文。

## 实际 API 验证

- 真实素材上传：HTTP 201，状态 REVIEW_QUEUED。
- 自动识别耗时：136 ms。
- Top-K 候选：4 个。
- 管理员分派 check1：HTTP 200，REVIEW_QUEUED，lock=3。
- 复核员开始复核：HTTP 200，REVIEWING，lock=4。
- 工作包：HTTP 200，候选 4 个。
- 人工确认：HTTP 200，COMPLETED，outcome=confirmed。

## 复核编辑链验证

- 裁剪版本保存：HTTP 201，lock=5。
- 预览旋转图：HTTP 200。
- 基于裁剪版本重新识别：HTTP 202，新 attempt，lock=7。
- 重新识别后人工确认：HTTP 200，COMPLETED，lock=8。
- 最终任务：COMPLETED，final_pattern=syn-radial，current version 与 current attempt 一致。

## 浏览器验证

使用系统 Edge 和 playwright-core 无头模式：

- 正常安全上下文页面上传：HTTP 201，REVIEW_QUEUED，4 个候选。
- 模拟 crypto.subtle 不存在的非安全上下文：页面显示降级提示，上传仍为 HTTP 201，REVIEW_QUEUED，4 个候选。
- 复核队列能看到新任务。
- 复核工作台能加载候选、预览、透视操作区，浏览器控制台无业务错误。

## 发布包验证

- 包内任务数：0。
- 包内会话数：0。
- 启用账号：4。
- 当前模型：1。
- 从发布目录在 8001 端口独立启动：health=live，root=200，登录=200，模型=200。
- 包内账号显示名：根管理员，中文正常。

## 尚未完成

- 当前模型为 synthetic 合成几何模型，不代表真实闽南花砖识别效果。
- 真实标签映射、真实训练和真实准确率仍未完成。
- HTTPS、公网反代、CSRF、限流、备份和生产安全仍未实施。
- 全量单元、API、E2E 自动测试套件与正式测试报告尚未完成。

## 登录问题修复

- 登录页不再展示演示账号、测试账号或账号选择器，不预填 `admin`；注册入口统一为“立即注册”。
- 错误凭据只显示“账号或密码不正确，请重新输入。”，不再展示错误代码、`request_id` 或服务端详情。
- 增加显示/隐藏密码、大写锁定提示与“记住账号”（仅保存用户名，不保存密码）。
- 注册页提供密码强度提示、两次密码一致性校验，注册成功后自动登录。
- Edge 无头实测：登录页与注册页 19 项检查通过；隔离数据库内完成注册自动登录、退出、回填账号与再次登录。

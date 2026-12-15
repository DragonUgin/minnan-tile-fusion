"""识别任务模块共享的状态集合与常量定义。"""

_ACTIVE_ATTEMPT_STATUSES = ("queued", "running")
_RECOGNIZING_STATUSES = ("RECOGNIZING", "RECOGNIZING_REVISION")
_CANCELLABLE_STATUSES = (
    "UPLOADED",
    "RECOGNIZING",
    "REVIEW_QUEUED",
    "REVIEWING",
    "RECOGNIZING_REVISION",
    "FAILED",
)
_METADATA_MAX_BYTES = 16 * 1024
_METADATA_MAX_DEPTH = 20
_ERROR_MESSAGES = {
    "MODEL_NOT_PUBLISHED": "没有可用的已发布模型与配置，可在发布后重试",
    "MODEL_ARTIFACT_INVALID": "模型包无效，任务可在修复后重试",
    "COVARIANCE_NUMERICALLY_UNSTABLE": "识别数值计算不稳定，任务可重试",
    "QUEUE_CLOSED": "识别执行器不可用，任务可稍后重试",
    "REVIEW_CAPACITY_EXCEEDED": "识别队列已满，任务可稍后重试",
    "INTERNAL_ERROR": "识别执行失败，任务可重试",
}
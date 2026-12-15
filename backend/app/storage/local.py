import hashlib
import io
import os
import re
import shutil
import uuid
import warnings
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

from PIL import Image, UnidentifiedImageError

from app.core.config import Settings
from app.core.errors import AppError, bad_request

_IMAGE_FORMATS = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "TIFF": ("image/tiff", ".tiff"),
    "BMP": ("image/bmp", ".bmp"),
    "WEBP": ("image/webp", ".webp"),
}
_KIND_DIRECTORIES = {
    "original": "assets/original",
    "derived": "assets/derived",
    "preview": "assets/previews",
    "sample_mapping": "assets/mappings",
    "model_package": "models",
    "model_report": "assets/reports",
    "export": "exports",
}
_ROOT_KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_MODEL_DIRECTORY_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_MODEL_FILENAMES = {"manifest.json", "arrays.npz", "dataset_manifest.json"}


@dataclass(frozen=True)
class StoredImage:
    storage_key: str
    original_filename: str | None
    media_type: str
    detected_format: str
    byte_size: int
    width: int
    height: int
    channels: int
    color_mode: str
    has_alpha: bool
    sha256: str
    metadata: dict[str, Any]


@dataclass(frozen=True)
class StoredBinary:
    storage_key: str
    original_filename: str | None
    byte_size: int
    sha256: str


@dataclass(frozen=True)
class StoredModelPackage:
    storage_key: str
    manifest: StoredBinary
    arrays: StoredBinary


@dataclass(frozen=True)
class SourceEntry:
    relative_path: str
    byte_size: int


@dataclass(frozen=True)
class SourceIssue:
    relative_path: str
    code: str
    message: str


@dataclass(frozen=True)
class SourceScan:
    entries: list[SourceEntry]
    issues: list[SourceIssue]
    truncated: bool


class LocalStorage:
    def __init__(self, settings: Settings) -> None:
        self.root = settings.storage_root
        self.max_upload_bytes = settings.max_upload_bytes
        self.max_image_pixels = settings.max_image_pixels
        self.allowlist = settings.import_allowlist
        self.import_max_files = settings.import_max_files
        self.alpha_background = settings.alpha_channels
        for directory in ("tmp", "db", "assets/original", "assets/derived", "assets/previews", "assets/mappings", "assets/reports", "models", "exports"):
            (self.root / directory).mkdir(parents=True, exist_ok=True)

    def store_image(
        self, stream: BinaryIO, original_filename: str | None, kind: str = "original"
    ) -> StoredImage:
        if kind not in {"original", "derived", "preview"}:
            raise ValueError("invalid image kind")
        temporary, size, digest = self._write_stream(stream, self.max_upload_bytes)
        try:
            image_info = self._decode_image(temporary)
            extension = _IMAGE_FORMATS[image_info["detected_format"]][1]
            key = f"{_KIND_DIRECTORIES[kind]}/{uuid.uuid4().hex}{extension}"
            destination = self._resolve(key)
            os.replace(temporary, destination)
            return StoredImage(
                storage_key=key,
                original_filename=self.safe_filename(original_filename),
                media_type=image_info["media_type"],
                detected_format=image_info["detected_format"],
                byte_size=size,
                width=image_info["width"],
                height=image_info["height"],
                channels=image_info["channels"],
                color_mode=image_info["color_mode"],
                has_alpha=image_info["has_alpha"],
                sha256=digest,
                metadata=image_info["metadata"],
            )
        except Exception:
            temporary.unlink(missing_ok=True)
            raise

    def inspect_image(self, data: bytes) -> StoredImage:
        temporary, size, digest = self._write_stream(io.BytesIO(data), self.max_upload_bytes)
        try:
            image_info = self._decode_image(temporary)
            return StoredImage(
                storage_key="",
                original_filename=None,
                media_type=image_info["media_type"],
                detected_format=image_info["detected_format"],
                byte_size=size,
                width=image_info["width"],
                height=image_info["height"],
                channels=image_info["channels"],
                color_mode=image_info["color_mode"],
                has_alpha=image_info["has_alpha"],
                sha256=digest,
                metadata=image_info["metadata"],
            )
        finally:
            temporary.unlink(missing_ok=True)

    def store_binary(
        self,
        stream: BinaryIO,
        original_filename: str | None,
        kind: str,
        extension: str,
        max_bytes: int,
    ) -> StoredBinary:
        if kind not in {"sample_mapping", "model_package", "model_report", "export"}:
            raise ValueError("invalid binary kind")
        if extension not in {".json", ".csv", ".npz", ".zip", ".bin"}:
            raise ValueError("invalid controlled extension")
        temporary, size, digest = self._write_stream(stream, max_bytes)
        try:
            key = f"{_KIND_DIRECTORIES[kind]}/{uuid.uuid4().hex}{extension}"
            os.replace(temporary, self._resolve(key))
            return StoredBinary(
                storage_key=key,
                original_filename=self.safe_filename(original_filename),
                byte_size=size,
                sha256=digest,
            )
        except Exception:
            temporary.unlink(missing_ok=True)
            raise

    def store_model_package(
        self,
        manifest_bytes: bytes,
        artifact_stream: BinaryIO,
        artifact_filename: str | None,
        max_bytes: int,
        storage_key: str | None = None,
    ) -> StoredModelPackage:
        """以临时目录和原子改名保存原始 manifest/NPZ，不覆盖既有模型包。"""
        if not isinstance(manifest_bytes, bytes) or not manifest_bytes or len(manifest_bytes) > 1024 * 1024:
            raise bad_request("MODEL_ARTIFACT_INVALID", "manifest.json为空或超过1 MiB")
        key = storage_key or f"models/{uuid.uuid4().hex}"
        destination = self._model_path(key)
        staging = self.root / "tmp" / f"model-{uuid.uuid4().hex}.dir"
        arrays_temporary: Path | None = None
        committed = False
        try:
            if destination.exists():
                raise AppError(409, "DUPLICATE_CONTENT", "模型包目录已存在，不覆盖历史包")
            staging.mkdir(parents=False, exist_ok=False)
            arrays_temporary, arrays_size, arrays_hash = self._write_stream(artifact_stream, max_bytes)
            os.replace(arrays_temporary, staging / "arrays.npz")
            arrays_temporary = None
            self._write_bytes_atomic(staging / "manifest.json", manifest_bytes)
            if destination.exists():
                raise AppError(409, "DUPLICATE_CONTENT", "模型包目录已存在，不覆盖历史包")
            os.replace(staging, destination)
            committed = True
            return StoredModelPackage(
                storage_key=key,
                manifest=StoredBinary(
                    storage_key=f"{key}/manifest.json",
                    original_filename="manifest.json",
                    byte_size=len(manifest_bytes),
                    sha256=hashlib.sha256(manifest_bytes).hexdigest(),
                ),
                arrays=StoredBinary(
                    storage_key=f"{key}/arrays.npz",
                    original_filename=self.safe_filename(artifact_filename),
                    byte_size=arrays_size,
                    sha256=arrays_hash,
                ),
            )
        except Exception as exc:
            if arrays_temporary is not None:
                arrays_temporary.unlink(missing_ok=True)
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            if committed and destination.exists():
                shutil.rmtree(destination, ignore_errors=True)
            if isinstance(exc, AppError):
                raise
            if isinstance(exc, OSError):
                raise AppError(503, "STORAGE_INSUFFICIENT", "无法安全写入受控模型目录") from exc
            raise

    def create_model_directory(self, storage_key: str) -> Path:
        path = self._model_path(storage_key)
        try:
            path.mkdir(parents=False, exist_ok=False)
            return path
        except FileExistsError as exc:
            raise AppError(409, "DUPLICATE_CONTENT", "模型包目录已存在，不覆盖历史包") from exc
        except OSError as exc:
            raise AppError(503, "STORAGE_INSUFFICIENT", "无法创建受控模型目录") from exc

    def model_directory_path(self, storage_key: str, *, must_exist: bool = True) -> Path:
        path = self._model_path(storage_key)
        if must_exist and not path.is_dir():
            raise AppError(503, "STORAGE_INSUFFICIENT", "受控模型目录不可用")
        return path

    def model_directory_exists(self, storage_key: str) -> bool:
        return self._model_path(storage_key).is_dir()

    def model_file_exists(self, storage_key: str, filename: str) -> bool:
        return self._model_file_path(storage_key, filename).is_file()

    def read_model_file(self, storage_key: str, filename: str, max_bytes: int) -> bytes:
        self._model_file_path(storage_key, filename)
        return self.read_bytes(f"{storage_key}/{filename}", max_bytes)

    def delete_model_directory(self, storage_key: str) -> None:
        """仅清理 models 下的单级受控目录，不接受任意路径。"""
        path = self._model_path(storage_key)
        try:
            if not path.exists():
                return
            if not path.is_dir():
                raise AppError(503, "STORAGE_INSUFFICIENT", "模型存储键不是受控目录")
            shutil.rmtree(path)
        except AppError:
            raise
        except OSError as exc:
            raise AppError(503, "STORAGE_INSUFFICIENT", "无法清理受控模型目录") from exc

    @staticmethod
    def receive_bytes(stream: BinaryIO, max_bytes: int) -> bytes:
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = stream.read(min(1024 * 1024, max_bytes + 1 - size))
            if not chunk:
                break
            size += len(chunk)
            if size > max_bytes:
                raise AppError(413, "IMAGE_TOO_LARGE", "文件超过允许的字节限制")
            chunks.append(chunk)
        if size == 0:
            raise bad_request("VALIDATION_ERROR", "上传文件不能为空")
        return b"".join(chunks)

    def read_bytes(self, storage_key: str, max_bytes: int | None = None) -> bytes:
        path = self.path_for(storage_key)
        limit = max_bytes or self.max_upload_bytes
        try:
            size = path.stat().st_size
            if size > limit:
                raise AppError(413, "IMAGE_TOO_LARGE", "文件超过允许的字节限制")
            with path.open("rb") as stream:
                data = stream.read(limit + 1)
            if len(data) > limit:
                raise AppError(413, "IMAGE_TOO_LARGE", "文件超过允许的字节限制")
            return data
        except FileNotFoundError as exc:
            raise AppError(503, "STORAGE_INSUFFICIENT", "受控资产文件不可用") from exc
        except OSError as exc:
            raise AppError(503, "STORAGE_INSUFFICIENT", "无法读取受控资产") from exc

    def path_for(self, storage_key: str) -> Path:
        return self._resolve(storage_key)

    def delete(self, storage_key: str) -> None:
        try:
            self._resolve(storage_key).unlink(missing_ok=True)
        except OSError:
            return

    def probe(self) -> bool:
        path = self.root / "tmp" / f"probe-{uuid.uuid4().hex}"
        try:
            with path.open("xb") as stream:
                stream.write(b"ok")
                stream.flush()
                os.fsync(stream.fileno())
            path.unlink()
            return True
        except OSError:
            path.unlink(missing_ok=True)
            return False

    def usage(self) -> dict[str, int]:
        usage = shutil.disk_usage(self.root)
        return {
            "total_bytes": usage.total,
            "free_bytes": usage.free,
            "used_bytes": usage.used,
            # 本系统存储目录自身的占用；used_bytes 是整块磁盘的占用，不能当作素材体积展示
            "app_bytes": self._directory_bytes(self.root),
        }

    @staticmethod
    def _directory_bytes(root: Path) -> int:
        total = 0
        for current, _directories, files in os.walk(root, followlinks=False):
            for name in files:
                try:
                    total += (Path(current) / name).stat().st_size
                except OSError:
                    continue
        return total

    def scan_source(self, root_key: str) -> SourceScan:
        root = self._source_root(root_key)
        entries: list[SourceEntry] = []
        issues: list[SourceIssue] = []
        truncated = False
        try:
            for current, directories, files in os.walk(root, followlinks=False):
                current_path = Path(current)
                directories.sort()
                files.sort()
                retained: list[str] = []
                for directory in directories:
                    candidate = current_path / directory
                    relative = candidate.relative_to(root).as_posix()
                    if candidate.is_symlink():
                        issues.append(SourceIssue(relative, "SYMLINK_REJECTED", "符号链接目录未纳入导入"))
                    else:
                        retained.append(directory)
                directories[:] = retained
                for filename in files:
                    candidate = current_path / filename
                    relative = candidate.relative_to(root).as_posix()
                    if candidate.is_symlink():
                        issues.append(SourceIssue(relative, "SYMLINK_REJECTED", "符号链接文件未纳入导入"))
                        continue
                    if not candidate.is_file():
                        issues.append(SourceIssue(relative, "NOT_REGULAR_FILE", "非常规文件未纳入导入"))
                        continue
                    if len(entries) >= self.import_max_files:
                        truncated = True
                        continue
                    try:
                        entries.append(SourceEntry(relative, candidate.stat().st_size))
                    except OSError:
                        issues.append(SourceIssue(relative, "SOURCE_READ_FAILED", "无法读取文件元数据"))
        except OSError as exc:
            raise AppError(503, "STORAGE_INSUFFICIENT", "无法扫描受控导入目录") from exc
        if truncated:
            issues.append(SourceIssue(".", "IMPORT_FILE_LIMIT_EXCEEDED", "导入目录超过文件数量上限"))
        return SourceScan(entries, issues, truncated)

    def read_source(self, root_key: str, relative_path: str, max_bytes: int | None = None) -> bytes:
        root = self._source_root(root_key)
        parts = self._safe_relative(relative_path)
        candidate = root.joinpath(*parts)
        current = root
        try:
            for part in parts:
                current = current / part
                if current.is_symlink():
                    raise bad_request("IMPORT_MAPPING_INVALID", "导入路径包含符号链接")
            resolved = candidate.resolve(strict=True)
            if os.path.commonpath([str(root), str(resolved)]) != str(root) or not resolved.is_file():
                raise bad_request("IMPORT_MAPPING_INVALID", "导入路径逃逸或不是常规文件")
            limit = max_bytes or self.max_upload_bytes
            if resolved.stat().st_size > limit:
                raise AppError(413, "IMAGE_TOO_LARGE", "源图像超过允许的字节限制")
            with resolved.open("rb") as stream:
                data = stream.read(limit + 1)
            if len(data) > limit:
                raise AppError(413, "IMAGE_TOO_LARGE", "源图像超过允许的字节限制")
            return data
        except AppError:
            raise
        except FileNotFoundError as exc:
            raise bad_request("IMPORT_MAPPING_INVALID", "映射引用的源文件不存在") from exc
        except OSError as exc:
            raise AppError(503, "STORAGE_INSUFFICIENT", "无法读取受控源文件") from exc

    @staticmethod
    def safe_filename(filename: str | None) -> str | None:
        if filename is None:
            return None
        basename = filename.replace("\\", "/").rsplit("/", 1)[-1]
        cleaned = "".join(character for character in basename if character.isprintable() and character not in {"\x00", "/", "\\"})
        cleaned = cleaned.strip().strip(".")
        return cleaned[:256] or "upload"

    def _decode_image(self, path: Path) -> dict[str, Any]:
        Image.MAX_IMAGE_PIXELS = self.max_image_pixels
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(path) as image:
                    detected_format = (image.format or "").upper()
                    if detected_format not in _IMAGE_FORMATS:
                        raise bad_request("IMAGE_UNSUPPORTED", "图像格式不受支持")
                    if detected_format == "TIFF" and getattr(image, "n_frames", 1) != 1:
                        raise bad_request("IMAGE_UNSUPPORTED", "多页TIFF暂不支持")
                    width, height = image.size
                    if width <= 0 or height <= 0 or width * height > self.max_image_pixels:
                        raise AppError(413, "IMAGE_PIXEL_LIMIT_EXCEEDED", "图像像素数超过限制")
                    page_count = getattr(image, "n_frames", 1)
                    try:
                        image.verify()
                    except RuntimeError as exc:
                        raise bad_request("IMAGE_DECODE_FAILED", "图像无法真实解码") from exc
                with Image.open(path) as decoded:
                    orientation = decoded.getexif().get(274, 1)
                    try:
                        decoded.load()
                    except RuntimeError as exc:
                        raise bad_request("IMAGE_DECODE_FAILED", "图像无法真实解码") from exc
                    if decoded.size != (width, height):
                        raise bad_request("IMAGE_DECODE_FAILED", "图像解码尺寸不一致")
                    bands = decoded.getbands()
                    has_alpha = "A" in bands or "transparency" in decoded.info
                    media_type = _IMAGE_FORMATS[detected_format][0]
                    return {
                        "media_type": media_type,
                        "detected_format": detected_format,
                        "width": width,
                        "height": height,
                        "channels": len(bands),
                        "color_mode": decoded.mode,
                        "has_alpha": has_alpha,
                        "metadata": {
                            "exif_orientation": orientation if isinstance(orientation, int) else 1,
                            "page_count": page_count,
                            "alpha_composite_background": list(self.alpha_background),
                        },
                    }
        except AppError:
            raise
        except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
            raise AppError(413, "IMAGE_PIXEL_LIMIT_EXCEEDED", "图像像素数超过限制") from exc
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
            raise bad_request("IMAGE_DECODE_FAILED", "图像无法真实解码") from exc

    def _write_stream(self, stream: BinaryIO, max_bytes: int) -> tuple[Path, int, str]:
        temporary = self.root / "tmp" / f"{uuid.uuid4().hex}.upload"
        digest = hashlib.sha256()
        size = 0
        try:
            with temporary.open("xb") as target:
                while True:
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    if not isinstance(chunk, bytes):
                        raise TypeError("binary stream required")
                    size += len(chunk)
                    if size > max_bytes:
                        raise AppError(413, "IMAGE_TOO_LARGE", "文件超过允许的字节限制")
                    digest.update(chunk)
                    target.write(chunk)
                target.flush()
                os.fsync(target.fileno())
            if size == 0:
                raise bad_request("VALIDATION_ERROR", "上传文件不能为空")
            return temporary, size, digest.hexdigest()
        except AppError:
            temporary.unlink(missing_ok=True)
            raise
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            raise AppError(503, "STORAGE_INSUFFICIENT", "无法安全写入临时文件") from exc

    def _model_path(self, storage_key: str) -> Path:
        parts = self._safe_relative(storage_key)
        if len(parts) != 2 or parts[0] != "models" or not _MODEL_DIRECTORY_NAME.fullmatch(parts[1]):
            raise bad_request("VALIDATION_ERROR", "模型存储键必须为models下的单级安全目录")
        raw = self.root.joinpath(*parts)
        current = self.root
        for part in parts:
            current = current / part
            if current.is_symlink():
                raise bad_request("VALIDATION_ERROR", "模型目录不允许符号链接")
        resolved = raw.resolve()
        if os.path.commonpath([str(self.root), str(resolved)]) != str(self.root):
            raise bad_request("VALIDATION_ERROR", "模型目录路径逃逸")
        return resolved

    def _model_file_path(self, storage_key: str, filename: str) -> Path:
        if filename not in _MODEL_FILENAMES:
            raise bad_request("VALIDATION_ERROR", "模型包文件名不受支持")
        path = self._model_path(storage_key) / filename
        if path.is_symlink():
            raise bad_request("VALIDATION_ERROR", "模型文件不允许符号链接")
        return path

    @staticmethod
    def _write_bytes_atomic(path: Path, payload: bytes) -> None:
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("xb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            raise AppError(503, "STORAGE_INSUFFICIENT", "无法原子写入模型文件") from exc

    def _resolve(self, storage_key: str) -> Path:
        parts = self._safe_relative(storage_key)
        path = self.root.joinpath(*parts).resolve()
        if os.path.commonpath([str(self.root), str(path)]) != str(self.root):
            raise bad_request("VALIDATION_ERROR", "存储键无效")
        return path

    def _source_root(self, root_key: str) -> Path:
        if not _ROOT_KEY.fullmatch(root_key) or root_key not in self.allowlist:
            raise forbidden_import_root()
        root = Path(self.allowlist[root_key]).resolve()
        try:
            if root.is_symlink() or not root.is_dir():
                raise bad_request("IMPORT_MAPPING_INVALID", "导入逻辑根不可用")
        except OSError as exc:
            raise AppError(503, "STORAGE_INSUFFICIENT", "导入逻辑根不可用") from exc
        return root

    @classmethod
    def normalize_relative_path(cls, value: str) -> str:
        return "/".join(cls._safe_relative(value))

    @staticmethod
    def _safe_relative(value: str) -> tuple[str, ...]:
        if not value or "\x00" in value or "\\" in value:
            raise bad_request("IMPORT_MAPPING_INVALID", "相对路径无效")
        path = PurePosixPath(value)
        if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
            raise bad_request("IMPORT_MAPPING_INVALID", "相对路径包含非法片段")
        if path.parts and ":" in path.parts[0]:
            raise bad_request("IMPORT_MAPPING_INVALID", "相对路径不能包含盘符")
        return path.parts


def forbidden_import_root() -> AppError:
    return bad_request("IMPORT_MAPPING_INVALID", "source_root_key不在服务端allowlist中")